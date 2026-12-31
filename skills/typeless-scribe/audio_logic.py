import sounddevice as sd
import soundfile as sf
import numpy as np
import queue
import threading
import time as _time
from history_manager import generate_audio_filename

# 最短錄音秒數，低於此值視為誤觸，不送 API
MIN_RECORD_SECONDS = 0.8
# 靜音門檻 (RMS 低於此值視為無人說話，設 0.0005 極限靈敏度兼顧筆電遠距內建麥克風)
SILENCE_THRESHOLD = 0.0005


def apply_soft_agc(
    audio_data: np.ndarray,
    rms: float,
    target_rms: float = 0.045,
    max_gain: float = 6.0,
    peak_limit: float = 0.85,
):
    """安全自動音量正規化 (Soft AGC)：將深夜輕聲錄音拉升至 Whisper 黃金清晰區間並防破音。"""
    if not (0.002 <= rms < 0.035) or audio_data.size == 0:
        return audio_data, rms, 1.0
    peak = float(np.max(np.abs(audio_data)))
    gain = min(target_rms / rms, max_gain, peak_limit / max(peak, 1e-6))
    if gain <= 1.05:
        return audio_data, rms, 1.0
    boosted = np.clip(audio_data * gain, -0.95, 0.95).astype(audio_data.dtype, copy=False)
    new_rms = float(np.sqrt(np.mean(boosted ** 2)))
    return boosted, new_rms, gain


class AudioRecorder:
    def __init__(self, samplerate=16000, channels=1):
        self.samplerate = samplerate
        self.channels = channels
        self.q = queue.Queue()
        self.recording = False
        self.stream = None
        self.start_time = 0
        self._pending_reset = False
        self._lock = threading.Lock()
        self._session_gen = 0

    def _close_stream_safe(self, stream):
        if stream is None:
            return
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def callback(self, indata, frames, time, status):
        if status:
            print(f"[Audio] warning: {status}")
        if self.recording:
            self.q.put(indata.copy())

    def reset_audio_engine(self, force=False):
        """重置底層 PortAudio 引擎與當前錄音串流 (用於休眠喚醒或裝置插拔時)"""
        # 防踩踏安全閥：若當前正在錄音中且非強制重置，將重置延後至錄音交付完畢後執行
        if self.recording and not force:
            print("[Audio] Active recording in progress; deferring audio pipeline reset until recording completes.")
            self._pending_reset = True
            return True

        self._pending_reset = False
        try:
            if self.stream is not None:
                try:
                    self.stream.stop()
                except Exception:
                    pass
                try:
                    self.stream.close()
                except Exception:
                    pass
                self.stream = None
            self.recording = False
            
            # 強制終止並重啟 PortAudio，刷新 Windows 音訊端點快取
            if hasattr(sd, '_terminate') and hasattr(sd, '_initialize'):
                sd._terminate()
                sd._initialize()
            print("[Audio] Sounddevice & PortAudio pipeline successfully reinitialized.")
            return True
        except Exception as e:
            print(f"[Audio] Reinitialize audio pipeline failed: {e}")
            return False

    def _check_and_run_pending_reset(self):
        """若錄音期間有延後的音訊引擎重置請求，在此安全執行"""
        if getattr(self, '_pending_reset', False):
            print("[Audio] Executing deferred audio pipeline reset after recording finished...")
            self.reset_audio_engine(force=True)

    def _find_wasapi_input_device(self):
        """優先尋找與目前系統預設麥克風同名之 Windows WASAPI 原生裝置，徹底繞開 MME 模擬層與取樣率錯亂"""
        try:
            default_info = sd.query_devices(kind='input')
            default_name = str(default_info.get('name', '')).strip()
            wasapi_idx = None
            for idx, api in enumerate(sd.query_hostapis()):
                if 'wasapi' in str(api.get('name', '')).lower():
                    wasapi_idx = idx
                    break
            if wasapi_idx is None:
                return None, None
            # 1. 優先同名精準匹配
            for i, d in enumerate(sd.query_devices()):
                if d.get('hostapi') == wasapi_idx and d.get('max_input_channels', 0) >= self.channels:
                    if str(d.get('name', '')).strip() == default_name:
                        return i, str(d.get('name', '')).strip()
            # 2. 次選前綴匹配（MME 名稱偶爾會被截斷至 31 字元）
            if default_name:
                for i, d in enumerate(sd.query_devices()):
                    if d.get('hostapi') == wasapi_idx and d.get('max_input_channels', 0) >= self.channels:
                        dname = str(d.get('name', '')).strip()
                        if dname.startswith(default_name) or default_name.startswith(dname):
                            return i, dname
        except Exception as e:
            print(f"[Audio] WASAPI probe failed: {e}")
        return None, None

    def _open_input_stream(self):
        """開啟錄音串流：優先 WASAPI 原生通道，失敗自動回退系統預設通道"""
        wasapi_dev, wasapi_name = self._find_wasapi_input_device()
        if wasapi_dev is not None:
            try:
                stream = sd.InputStream(
                    device=wasapi_dev,
                    samplerate=self.samplerate,
                    channels=self.channels,
                    callback=self.callback
                )
                stream.start()
                print(f"[Audio] Using WASAPI native input [{wasapi_dev}]: {wasapi_name} ({self.samplerate}Hz)")
                return stream
            except Exception as we:
                print(f"[Audio] WASAPI open failed ({we}), falling back to default input device...")
        stream = sd.InputStream(
            samplerate=self.samplerate,
            channels=self.channels,
            callback=self.callback
        )
        stream.start()
        return stream

    def start_recording(self):
        with self._lock:
            self._session_gen += 1
            my_gen = self._session_gen
            stale_stream = self.stream
            self.stream = None
            self.recording = True
            self.q = queue.Queue()
            self.start_time = _time.time()
        self._close_stream_safe(stale_stream)

        try:
            new_stream = self._open_input_stream()
        except Exception as e:
            print(f"[Audio] Failed to open InputStream ({e}), triggering self-healing reset...")
            # 若已被 stop 取消則不再重試
            with self._lock:
                if my_gen != self._session_gen or not self.recording:
                    print("[Audio] Stale start cancelled during error recovery.")
                    return
            # 發生例外時，自動重置 PortAudio 引擎並重試一次 (隨需自癒)
            if self.reset_audio_engine(force=True):
                _time.sleep(0.05)
                with self._lock:
                    if my_gen != self._session_gen:
                        print("[Audio] Stale start cancelled after reset.")
                        return
                    self.recording = True
                new_stream = self._open_input_stream()
                print("[Audio] Self-healing succeeded: InputStream started on second attempt.")
            else:
                raise e

        with self._lock:
            if my_gen != self._session_gen or not self.recording:
                # 在開串流期間已觸發 stop 或新一輪 start，立刻關閉此過期串流防止疊開
                print(f"[Audio] Stale stream open cancelled (gen {my_gen} != {self._session_gen}), preventing overlap.")
                stale = new_stream
            else:
                stale = self.stream
                self.stream = new_stream
                stale = None
        if stale is not None:
            self._close_stream_safe(stale)

    def stop_recording(self):
        """停止錄音，回傳 (file_path, duration_sec, reason) 或 (None, 0, reason)"""
        with self._lock:
            self._session_gen += 1
            was_recording = self.recording
            self.recording = False
            stream_to_close = self.stream
            self.stream = None
            start_time = self.start_time
            q_local = self.q

        self._close_stream_safe(stream_to_close)

        if not was_recording:
            self._check_and_run_pending_reset()
            return None, 0, "not_recording"

        duration = _time.time() - start_time
        
        # 防呆：錄音時間太短，視為誤觸
        if duration < MIN_RECORD_SECONDS:
            print(f"[Audio] Recording only {duration:.1f}s, below {MIN_RECORD_SECONDS}s threshold, ignored.")
            self._check_and_run_pending_reset()
            return None, 0, "too_short"
        
        audio_data = []
        while not q_local.empty():
            audio_data.append(q_local.get())
            
        if not audio_data:
            print("[Audio] No audio data captured.")
            self._check_and_run_pending_reset()
            return None, 0, "no_data"
            
        audio_data = np.concatenate(audio_data, axis=0)
        
        # 靜音偵測：若音量太低，跳過送 API (0.0005 靈敏門檻兼顧筆電)
        rms = float(np.sqrt(np.mean(audio_data ** 2)))
        if rms < SILENCE_THRESHOLD:
            print(f"[Audio] Volume too low (RMS={rms:.4f}), ignored.")
            self._check_and_run_pending_reset()
            return None, 0, f"silence_{rms:.4f}"

        # Soft AGC 安全音量正規化：拉升輕聲語音至清晰區間
        audio_data, final_rms, agc_gain = apply_soft_agc(audio_data, rms)

        # 動態真實取樣率自動校正：防範 USB 麥克風/MME 驅動誤送 32kHz(2x)/48kHz(3x) 導致音檔變慢動作怪聲
        effective_sr = self.samplerate
        expected_dur = len(audio_data) / float(self.samplerate)
        if duration > 0:
            sr_ratio = expected_dur / duration
            if sr_ratio > 1.25 or sr_ratio < 0.80:
                raw_sr = len(audio_data) / duration
                std_srs = (8000, 16000, 22050, 24000, 32000, 44100, 48000, 96000)
                nearest = min(std_srs, key=lambda s: abs(s - raw_sr))
                if abs(nearest - raw_sr) / float(nearest) <= 0.10:
                    effective_sr = nearest
                else:
                    effective_sr = max(8000, int(round(raw_sr)))
                print(
                    f"[Audio] ⚠️ 偵測到取樣率異常偏移: wall={duration:.1f}s vs wav={expected_dur:.1f}s "
                    f"(ratio={sr_ratio:.2f}x) -> 自動校正寫入 SR={effective_sr}Hz，並排程強制重置 PortAudio 引擎"
                )
                # 僅改寫檔 SR 無法修復已錯亂之 USB/MME 緩衝區音質，必須強制重置 PortAudio 讓下一句恢復純淨 16kHz
                self._pending_reset = True
        
        # 儲存到音檔快取目錄 (帶時間戳)
        output_path = generate_audio_filename()
        try:
            sf.write(output_path, audio_data, effective_sr)
        except Exception as e:
            print(f"[Audio] Warning: Failed to write to {output_path} ({e}), falling back to local fallback...")
            try:
                import os
                fallback_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp_audio")
                os.makedirs(fallback_dir, exist_ok=True)
                output_path = os.path.join(fallback_dir, f"temp_{int(_time.time())}.wav")
                sf.write(output_path, audio_data, effective_sr)
            except Exception as e2:
                print(f"[Audio] Critical: Audio write failed completely ({e2})")
                self._check_and_run_pending_reset()
                return None, 0, "write_failed"

        if agc_gain > 1.05:
            print(f"[Audio] Recorded {duration:.1f}s (RMS={rms:.4f} -> AGC {final_rms:.4f}, x{agc_gain:.1f}) -> {output_path}")
        else:
            print(f"[Audio] Recorded {duration:.1f}s (RMS={rms:.4f}) -> {output_path}")
        self._check_and_run_pending_reset()
        return output_path, round(duration, 1), "ok"
