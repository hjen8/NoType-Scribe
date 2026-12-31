import threading
from pynput import keyboard
import pyperclip
import time
import pyautogui
# 物理關閉 PyAutoGUI FailSafe 防暴衝保護：NoType 僅使用純鍵盤 hotkey('ctrl', 'v')，絕無自動滑鼠移動代碼
# 徹底根除當滑鼠游標停留在螢幕四角或延伸螢幕邊緣時引發 FailSafeException 阻截文字貼上
pyautogui.FAILSAFE = False
from ui_manager import ui
from audio_logic import AudioRecorder
from groq_api import transcribe_audio, generate_notes, safe_print, record_recent_utterance, get_recent_context, was_last_stt_groq_403, was_last_stt_groq_429
from history_manager import HistoryRecord, add_record
from power_monitor import PowerMonitor

# 將所有可能的 Alt 鍵名稱統一列出，確保相容性
ALT_KEYS = {keyboard.Key.alt_l, keyboard.Key.alt_r}
# 某些鍵盤佈局有 alt_gr，也納入保護
try:
    ALT_KEYS.add(keyboard.Key.alt)
except AttributeError:
    pass
try:
    ALT_KEYS.add(keyboard.Key.alt_gr)
except AttributeError:
    pass
def _is_right_alt(key):
    if key in {keyboard.Key.alt_r, getattr(keyboard.Key, 'alt_gr', None)}:
        return True
    if hasattr(key, 'vk') and key.vk == 165:
        return True
    return False


def _is_tilde(key):
    if hasattr(key, 'vk') and key.vk == 192:
        return True
    if hasattr(key, 'char') and key.char in ('`', '~'):
        return True
    return False

def _is_shift(key):
    return key in {keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r}

def _is_ctrl(key):
    return key in {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r}

def _is_alt(key):
    return key in {keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r}

class KeyboardManager:
    def __init__(self):
        self.recorder = AudioRecorder()
        self.is_recording = False
        self.alt_r_pressed = False
        self.alt_r_down_time = 0.0
        self.tilde_pressed = False
        self.tilde_down_time = 0.0
        self.ctrl_tilde_pressed = False
        self.alt_tilde_pressed = False
        self.shift_pressed = False
        self.ctrl_pressed = False
        self.alt_pressed = False
        self.listener = None
        self.target_hwnd = None
        self.app_context = None
        self.power_monitor = PowerMonitor(on_resume=self._on_system_resume)
        self.timeout_timer = None
        self._watchdog_running = False
        self._watchdog_thread = None

    def _on_system_resume(self, reason: str):
        # 移交後台線程執行，絕對嚴禁阻塞主線程或系統消息隊列
        def _worker():
            safe_print(f"[Power] Audio stream reconnect triggered by {reason}...")
            success = self.recorder.reset_audio_engine()
            if success and "Wake-up" in reason:
                try:
                    # 若為裝置硬體變更且正在錄音中，reset 已被安全延後，不彈出非預期的系統喚醒提示
                    if not getattr(self.recorder, '_pending_reset', False):
                        ui.toast("⚡ 系統喚醒：音訊串流已全自動重連！", is_error=False, duration=2500)
                except Exception as e:
                    safe_print(f"[Power] UI toast error: {e}")
        threading.Thread(target=_worker, daemon=True).start()

    def _detect_app_context(self, hwnd) -> dict:
        import ctypes
        import os
        
        if not hwnd:
            return {"name": "general", "title": "", "mode": "general"}
            
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        
        title_buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title_buf, 512)
        title = title_buf.value.lower()
        
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        
        proc_name = ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h_proc:
            exe_buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if kernel32.QueryFullProcessImageNameW(h_proc, 0, exe_buf, ctypes.byref(size)):
                proc_name = os.path.basename(exe_buf.value).lower()
            kernel32.CloseHandle(h_proc)
            
        chat_exes = {"line.exe", "discord.exe", "telegram.exe", "wechat.exe", "whatsapp.exe", "messenger.exe"}
        email_exes = {"outlook.exe", "thunderbird.exe", "mail.exe", "teams.exe", "slack.exe"}
        doc_exes = {"winword.exe", "powerpnt.exe", "excel.exe", "obsidian.exe", "notion.exe", "onenote.exe", "typora.exe", "notepad.exe"}
        code_exes = {"code.exe", "windowsterminal.exe", "powershell.exe", "cmd.exe", "pycharm64.exe", "devenv.exe", "antigravity.exe"}
        
        if proc_name in chat_exes or any(k in title for k in ["line", "discord", "wechat", "telegram"]):
            return {"name": proc_name or "chat", "title": title, "mode": "chat"}
        elif proc_name in email_exes or any(k in title for k in ["outlook", "gmail", "mail", "teams", "slack"]):
            return {"name": proc_name or "email", "title": title, "mode": "email"}
        elif proc_name in doc_exes or any(k in title for k in ["word", "powerpoint", "obsidian", "notion", "記事本"]):
            return {"name": proc_name or "doc", "title": title, "mode": "doc"}
        elif proc_name in code_exes or any(k in title for k in ["visual studio", "terminal", "command prompt", "powershell", "antigravity"]):
            return {"name": proc_name or "code", "title": title, "mode": "code"}
            
        return {"name": proc_name or "general", "title": title, "mode": "general"}

    def _get_selected_text(self):
        import pyautogui
        pyautogui.FAILSAFE = False
        old_clip = ""
        try:
            old_clip = pyperclip.paste()
        except Exception:
            pass
            
        pyperclip.copy("")
        time.sleep(0.05)
        
        # 強制釋放可能被使用者手動按住的修飾鍵（特別是 Shift 鍵！否則在 Antigravity/Chrome/VSCode 中會觸發 Ctrl+Shift+C 開發者工具而非複製文字）
        for k in ['shift', 'shiftleft', 'shiftright', 'alt', 'altleft', 'altright']:
            try:
                pyautogui.keyUp(k)
            except Exception:
                pass
                
        time.sleep(0.05)
        pyautogui.hotkey('ctrl', 'c')
        time.sleep(0.15)
        
        selected = ""
        try:
            selected = pyperclip.paste()
        except Exception:
            pass
            
        # 若第一次未取到（可能特定應用程式稍微卡頓），重試一次
        if not selected or not selected.strip():
            time.sleep(0.05)
            pyautogui.hotkey('ctrl', 'c')
            time.sleep(0.12)
            try:
                selected = pyperclip.paste()
            except Exception:
                pass
            
        if not selected or not selected.strip():
            try:
                if old_clip:
                    pyperclip.copy(old_clip)
            except Exception:
                pass
            return None, None
            
        return selected.strip(), old_clip

    def _force_focus_and_paste(self, target_hwnd, text, wrong_text=None, old_clip=None):
        import ctypes
        import pyautogui
        pyautogui.FAILSAFE = False
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        
        time.sleep(0.25)
        # 1. 精準將 Windows 焦點拉回使用者的編輯器視窗 (例如 Word、記事本)
        if target_hwnd:
            try:
                cur_th = kernel32.GetCurrentThreadId()
                tgt_th = user32.GetWindowThreadProcessId(target_hwnd, None)
                if cur_th != tgt_th:
                    user32.AttachThreadInput(cur_th, tgt_th, True)
                    user32.ShowWindow(target_hwnd, 5) # SW_SHOW
                    user32.SetForegroundWindow(target_hwnd)
                    user32.AttachThreadInput(cur_th, tgt_th, False)
                else:
                    user32.SetForegroundWindow(target_hwnd)
            except Exception as e:
                print(f"[Focus Warning] {e}")
                
        time.sleep(0.15)
        
        # 2. 強制釋放所有可能殘留的修飾鍵
        for k in ['shift', 'alt', 'altright', 'ctrl']:
            try:
                pyautogui.keyUp(k)
            except Exception:
                pass
                
        time.sleep(0.05)
        
        # 3. 智慧反白校正：檢查錯字是否依然處於反白狀態
        # 若 Word 將選取範圍瓦解、游標停在錯字後方，自動往左反向選取對應字數，100% 確保覆蓋替換！
        if wrong_text:
            pyperclip.copy("")
            time.sleep(0.02)
            pyautogui.hotkey('ctrl', 'c')
            time.sleep(0.08)
            current_selected = pyperclip.paste()
            
            if not current_selected:
                num_chars = len(wrong_text)
                for _ in range(num_chars):
                    pyautogui.hotkey('shift', 'left')
                    time.sleep(0.02)
                print(f"[Smart Replace] Re-selected {num_chars} chars backwards for '{wrong_text}'")
        
        # 4. 複製並貼上新文字
        pyperclip.copy(text)
        time.sleep(0.08)
        pyautogui.hotkey('ctrl', 'v')
        print(f"[Paste OK] Text '{text}' successfully replaced '{wrong_text}' in HWND {target_hwnd}")
        
        # 5. 留 1.5 秒緩衝再還原剪貼簿，確保 Word 徹底吃進文字
        if old_clip:
            time.sleep(1.5)
            try:
                pyperclip.copy(old_clip)
            except Exception:
                pass

    def _rephrase_selection_thread(self, selected_text, old_clip, target_hwnd):
        try:
            ui.toast("⏳ 正在重新修飾選取文字...", is_error=False, duration=2000)
            refined = generate_notes(selected_text)
            self._force_focus_and_paste(target_hwnd, refined, selected_text, old_clip)
            ui.toast("✅ 選取文字已重新修飾替換！", is_error=False, duration=2000)
        except Exception as e:
            print(f"[Rephrase Error] {e}")
            ui.toast(f"⚠️ 修飾失敗: {e}", is_error=True, duration=3000)

    def trigger_quick_learn(self):
        """觸發桌面反白文字極速教學與自適應學習浮窗 (以 Ctrl+~ 為專屬熱鍵，無反白亦秒開手動輸入)"""
        import ctypes
        target_hwnd = ctypes.windll.user32.GetForegroundWindow()
        selected_text, old_clip = self._get_selected_text()

        def on_saved(correct_word):
            if selected_text:
                def paste_worker():
                    self._force_focus_and_paste(target_hwnd, correct_word, selected_text, old_clip)
                threading.Thread(target=paste_worker, daemon=True).start()
                    
        ui.msg_queue.put(('open_quick_learn', selected_text or "", on_saved))

    def trigger_rephrase(self):
        """觸發桌面反白文字重新修飾與潤飾 (以 Alt+~ 為專屬熱鍵，免 Fn、徹底根除飛航模式衝突)"""
        import ctypes
        target_hwnd = ctypes.windll.user32.GetForegroundWindow()
        selected_text, old_clip = self._get_selected_text()
        if not selected_text:
            ui.toast("⚠️ 請先用滑鼠反白選取要修飾的文字", is_error=True, duration=2500)
            return

        threading.Thread(
            target=self._rephrase_selection_thread,
            args=(selected_text, old_clip, target_hwnd),
            daemon=True
        ).start()

    def process_audio_thread(self, file_path, duration_sec, app_context=None, target_hwnd=None, ambient_context=""):
        record = HistoryRecord(
            duration_sec=duration_sec,
            audio_path=file_path
        )
        t_start_all = time.time()
        t_stt = 0.0
        t_llm = 0.0
        try:
            app_mode = app_context.get('mode', 'general') if app_context else 'general'
            app_name = app_context.get('name', '') if app_context else ''
            win_title = app_context.get('title', '') if app_context else ''
            recent_context = get_recent_context(app_name=app_name, window_title=win_title)
            if recent_context:
                safe_print(f"[Memory] 帶入短期記憶 ({app_name}): {recent_context}")
            safe_print("\n[STT] Starting transcription...")
            start = time.time()
            transcript, is_offline = transcribe_audio(file_path, return_meta=True, recent_context=recent_context, duration_sec=duration_sec)
            t_stt = time.time() - start
            safe_print(f"[STT] Done ({t_stt:.1f}s, offline={is_offline}): {transcript}")

            if not transcript or not transcript.strip():
                safe_print("[STT] No valid speech detected.")
                ui.msg_queue.put('hide_floating')
                record.status = "failed"
                record.error_msg = "未偵測到清晰語音"
                record.refined_text = "(未偵測到語音)"
                add_record(record)
                ui.msg_queue.put('refresh_history')
                ui.toast("未偵測到清晰語音，請重試", is_error=True, duration=2500)
                return
            
            record.raw_text = transcript.strip()
            
            groq_403_blocked = bool(is_offline and was_last_stt_groq_403())
            groq_429_blocked = bool(is_offline and was_last_stt_groq_429())
            if is_offline and not groq_403_blocked and not groq_429_blocked:
                # 真離線備援模式：跳過雲端 LLM，直接套用本機物理字典與糾錯庫，極速完成並提示長官
                ui.toast("📡 離線備援：已使用地端語音辨識！", is_error=False, duration=3000)
                from learning_manager import apply_corrections
                from groq_api import apply_dictionary_post_process
                refined_text = apply_dictionary_post_process(apply_corrections(transcript.strip(), ambient_context=ambient_context), ambient_context=ambient_context)
                record.error_msg = "(地端離線備援)"
            else:
                if groq_403_blocked:
                    now_ts = time.time()
                    last_warn = getattr(self, '_last_vpn_403_toast_ts', 0)
                    if now_ts - last_warn > 120:
                        self._last_vpn_403_toast_ts = now_ts
                        ui.toast("⚠️ 偵測到 VPN/網路遭 Groq 403 阻擋，已切換「地端聽寫 ＋ Gemini 雲端修飾」救場！", is_error=True, duration=4500)
                    record.error_msg = "(Groq 403 ➔ 地端+Gemini救場)"
                elif groq_429_blocked:
                    record.error_msg = "(Groq 429 ➔ 地端+雲端LLM修飾)"

                app_mode = app_context.get('mode', 'general') if app_context else 'general'
                app_name = app_context.get('name', 'App') if app_context else 'App'
                safe_print(f"[LLM] Starting refinement with App Mode: '{app_mode}' ({app_name}) | Ambient: {len(ambient_context)} chars | GeminiOnly={groq_403_blocked}...")
                start = time.time()
                
                def notify_switch(msg):
                    ui.toast(msg, is_error=False, duration=3500)
                    
                try:
                    refined_text = generate_notes(
                        transcript,
                        on_model_switch=notify_switch,
                        app_mode=app_mode,
                        ambient_context=ambient_context,
                        recent_context=recent_context,
                        prefer_gemini_only=groq_403_blocked
                    )
                except Exception as llm_err:
                    safe_print(f"[LLM Fallback] ⚠️ LLM 服務異常 ({llm_err})，自動降級使用原始逐字稿並套用糾錯字典！")
                    from learning_manager import apply_corrections
                    from groq_api import apply_dictionary_post_process
                    refined_text = apply_dictionary_post_process(apply_corrections(transcript.strip(), ambient_context=ambient_context), ambient_context=ambient_context)
                    
                t_llm = time.time() - start
                safe_print(f"[LLM] Done ({t_llm:.1f}s): {refined_text}")
            
            # 【物理層零空值熔斷保險 (Zero-Empty Fallback)】
            # 若 LLM 回傳空字串或僅含空白，強制自動降級使用原始逐字稿，徹底杜絕空字串存檔與貼空
            if not refined_text or not refined_text.strip():
                safe_print("[LLM Fallback] ⚠️ LLM 回傳空字串，自動降級使用原始逐字稿！")
                from learning_manager import apply_corrections
                from groq_api import apply_dictionary_post_process
                refined_text = apply_dictionary_post_process(apply_corrections(transcript.strip()))
            else:
                refined_text = refined_text.strip()
            
            record.status = "success"
            record.refined_text = refined_text
            add_record(record)
            record_recent_utterance(refined_text, app_name=app_name, window_title=win_title)
            
            # 確保焦點鎖定在原本說話的視窗 (若本來就在前景，不重置以保護 Electron/Webview 內部游標)
            if target_hwnd:
                try:
                    import ctypes
                    fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
                    if fg_hwnd != target_hwnd:
                        cur_th = ctypes.windll.kernel32.GetCurrentThreadId()
                        tgt_th = ctypes.windll.user32.GetWindowThreadProcessId(target_hwnd, None)
                        if cur_th != tgt_th:
                            ctypes.windll.user32.AttachThreadInput(cur_th, tgt_th, True)
                            ctypes.windll.user32.SetForegroundWindow(target_hwnd)
                            ctypes.windll.user32.AttachThreadInput(cur_th, tgt_th, False)
                        else:
                            ctypes.windll.user32.SetForegroundWindow(target_hwnd)
                        time.sleep(0.05)
                except Exception:
                    pass
            
            # 替換為 AI 修飾後的文字，並永久保留於剪貼簿供備援手動貼上 (長官隨時按 Ctrl+V 均可貼出)
            pyperclip.copy(refined_text)
            time.sleep(0.08)  # 確保 Windows 剪貼簿已經準備好
            
            import pyautogui
            pyautogui.FAILSAFE = False
            # 僅在修飾鍵物理處於按下狀態時才釋放，杜絕盲發 keyUp('alt') 觸發 Windows/VS Code 選單列焦點搶奪
            try:
                import ctypes
                user32 = ctypes.windll.user32
                for vk, name in [(0x10, 'shift'), (0x11, 'ctrl'), (0x12, 'alt')]:
                    if (user32.GetAsyncKeyState(vk) & 0x8000) != 0:
                        try:
                            pyautogui.keyUp(name)
                        except Exception:
                            pass
            except Exception:
                pass
            
            # 模擬送出 Ctrl+V (純粹貼上，零按鍵干擾，確保游標與各應用程式內部選取狀態 100% 穩定)
            pyautogui.hotkey('ctrl', 'v')
            print(f"[OK] Text pasted to cursor! (Mode: {app_mode})")
            
            # 4. 關鍵防護：貼上就緒後，隱藏懸浮窗並安全通知 UI 刷新歷史面板
            ui.msg_queue.put('hide_floating')
            ui.msg_queue.put('refresh_history')
            
            # 耗時透明化診斷：若整體超過 2.5 秒，主動彈出白話耗時分析
            total_time = time.time() - t_start_all
            if total_time > 2.5:
                ui.toast(f"⏱️ 總耗時 {total_time:.1f}s (轉錄: {t_stt:.1f}s | 修飾: {t_llm:.1f}s)", is_error=False, duration=3500)
            
        except Exception as e:
            ui.msg_queue.put('hide_floating')
            err_msg = str(e)
            print(f"[ERROR] {err_msg}")
            record.status = "failed"
            record.error_msg = err_msg
            record.refined_text = f"({err_msg[:50]})"
            add_record(record)
            ui.msg_queue.put('refresh_history')
            
            if "NEED_KEY" in err_msg:
                clean_msg = err_msg.replace("NEED_KEY:", "").strip()
                ui.toast(f"🔑 {clean_msg}", is_error=True, duration=4500)
                ui.msg_queue.put('open_settings')
            elif "💡" in err_msg:
                ui.toast(err_msg, is_error=False, duration=4000)
            else:
                ui.toast(f"⚠️ {err_msg}", is_error=True, duration=4000)

    def _start_recording(self):
        if self.is_recording:
            return
        self.is_recording = True
        import ctypes
        self.target_hwnd = ctypes.windll.user32.GetForegroundWindow()
        self.app_context = self._detect_app_context(self.target_hwnd)
        self.ambient_context = ""
        
        print(f"\n[REC] Recording requested... (Active App: {self.app_context['name']} | Mode: {self.app_context['mode']})")
        ui.msg_queue.put('show_floating')
        
        # 啟動 120 秒單次錄音超時防忘安全定時器 (1-52)
        if self.timeout_timer:
            try:
                self.timeout_timer.cancel()
            except Exception:
                pass
        self.timeout_timer = threading.Timer(120.0, self._on_recording_timeout)
        self.timeout_timer.daemon = True
        self.timeout_timer.start()
        
        # 核心解耦：將音效卡串流開啟 (sd.InputStream) 與畫面嗅探全面移入後台線程！
        # 讓 Windows 底層低階鍵盤鉤子 (_win32_filter) 在 < 0.05ms 內極速向 Windows OS 返回！
        # 徹底杜絕 Windows LowLevelHooksTimeout (200ms) 靜默拔鉤與整台筆電鍵盤卡死癱瘓致命問題！
        # 核心解耦：將畫面嗅探與音效卡串流開啟完全拆為兩條獨立後台線程！
        # 1) 畫面嗅探僅作 LLM 補充熱詞，絕對不可阻塞麥克風啟動（防 everything.exe 等巨量清單 UIA 卡死）
        target_hwnd = self.target_hwnd
        app_name = self.app_context.get('name', '')
        def _ambient_worker():
            try:
                from screen_context import get_foreground_window_text
                text = get_foreground_window_text(target_hwnd, app_name=app_name)
                if text:
                    self.ambient_context = text
                    safe_print(f"[Ambient] 畫面語境嗅探完成 ({len(text)} 字元)")
            except Exception as e:
                safe_print(f"[Ambient Sniff Error] {e}")

        # 2) 麥克風啟動立即執行，零等待、零阻塞
        def _start_worker():
            try:
                self.recorder.start_recording()
                safe_print(f"[REC] Audio stream active (App: {app_name})")
            except Exception as e:
                safe_print(f"[REC Start Error] {e}")
                self.is_recording = False
                ui.msg_queue.put('hide_floating')
                try:
                    ui.toast(f"⚠️ 麥克風啟動異常: {e}", is_error=True, duration=3500)
                except Exception:
                    pass

        threading.Thread(target=_start_worker, daemon=True).start()
        threading.Thread(target=_ambient_worker, daemon=True).start()

    def _on_recording_timeout(self):
        """單次錄音達 120 秒上限時自動觸發安全截斷與處理 (1-52)"""
        if self.is_recording:
            safe_print("[Timeout Guard] ⏳ 單次錄音已達 120 秒上限，自動觸發安全截斷...")
            try:
                ui.toast("⏳ 單次錄音已達 120 秒上限，已自動停止並處理！", is_error=False, duration=3500)
            except Exception as e:
                safe_print(f"[Timeout Guard] UI toast error: {e}")
            self._stop_recording_and_process(trigger_type="Timeout Guard (120s)")

    def _stop_recording_and_process(self, trigger_type="Toggle"):
        if not self.is_recording:
            return
        self.is_recording = False
        
        # 立即重設按鍵狀態旗標防呆，防止任何漏按鍵或卡鍵
        self.tilde_pressed = False
        self.alt_r_pressed = False
        self.tilde_down_time = 0.0
        self.alt_r_down_time = 0.0
        self.alt_pressed = False
        self.ctrl_pressed = False
        self.alt_tilde_pressed = False
        self.ctrl_tilde_pressed = False
        
        # 1. 立即將懸浮視窗轉為 AI 辨識修飾中狀態（杜絕黑盒等待焦慮，貼上後才隱藏）
        ui.msg_queue.put('show_processing')
        
        # 2. 錄音正常停止，立即取消超時定時器
        if self.timeout_timer:
            try:
                self.timeout_timer.cancel()
            except Exception:
                pass
            self.timeout_timer = None
            
        # 3. 核心解耦：將 stop_recording 與音訊存檔、STT 辨識完全移入獨立後台線程！
        # 讓 Windows 底層鍵盤鉤子 (_win32_filter) 在 <0.1ms 內立即向 Windows OS 返回！
        # 徹底杜絕 Windows LowLevelHooksTimeout (200ms) 靜默拔勾 (Unhook) 致命問題！
        def _stop_worker():
            print(f"[REC] Recording stopped ({trigger_type}), processing in background...")
            reason = "ok"
            try:
                res = self.recorder.stop_recording()
                if len(res) == 3:
                    file_path, duration_sec, reason = res
                else:
                    file_path, duration_sec = res
            except Exception as e:
                print(f"[REC] Exception in stop_recording: {e}")
                file_path, duration_sec, reason = None, 0, str(e)
            
            if file_path:
                self.process_audio_thread(
                    file_path, duration_sec, self.app_context, self.target_hwnd, self.ambient_context
                )
            else:
                ui.msg_queue.put('hide_floating')
                if reason == "too_short":
                    ui.toast("⏱ 錄音時間過短 (未滿 0.8 秒)，請說完再按停止", is_error=False, duration=2500)
                elif reason.startswith("silence"):
                    ui.toast("🔇 麥克風音量過小，請靠近麥克風或調大輸入音量", is_error=True, duration=3500)
                elif reason == "no_data":
                    ui.toast("⚠️ 麥克風未擷取到音訊，請檢查 Windows 麥克風權限", is_error=True, duration=3500)
                elif reason == "not_recording":
                    ui.toast("⚠️ 錄音狀態異常或已被提前結束，請再按一次重試", is_error=True, duration=3000)
                else:
                    ui.toast(f"⚠️ 錄音未完成 ({reason})，請再試一次", is_error=True, duration=3000)
                
            try:
                from backup_manager import sync_device_diagnostics
                sync_device_diagnostics()
            except Exception:
                pass
        
        threading.Thread(target=_stop_worker, daemon=True).start()

    def _win32_filter(self, msg, data):
        from pynput._util.win32 import SystemHook
        SuppressException = SystemHook.SuppressException
        should_suppress = False
        try:
            # 1. 支援波浪鍵 ~ (VK_OEM_3 = 192)，單鍵雙模態 (單擊 Toggle / 長按放開)，特別適用於 ThinkPad 與各廠筆電
            if data.vkCode == 192:
                import ctypes
                user32 = ctypes.windll.user32
                shift_down = (user32.GetAsyncKeyState(0x10) & 0x8000) != 0
                ctrl_down = (user32.GetAsyncKeyState(0x11) & 0x8000) != 0
                alt_down = (user32.GetAsyncKeyState(0x12) & 0x8000) != 0

                # 嚴格取決於物理硬體狀態，徹底杜絕 self.alt_pressed 卡死導致單按 ~ 誤判為 Alt + ~
                is_ctrl = ctrl_down
                is_alt = alt_down
                self.ctrl_pressed = ctrl_down
                self.alt_pressed = alt_down

                # (1) 筆電免 Fn 專屬熱鍵：Ctrl + ~ (桌面文字極速糾錯學習，有選取填入、無選取手動輸入)
                if is_ctrl and not is_alt:
                    if msg in (0x100, 0x104):  # WM_KEYDOWN / WM_SYSKEYDOWN
                        if not getattr(self, 'ctrl_tilde_pressed', False):
                            self.ctrl_tilde_pressed = True
                            threading.Thread(target=self.trigger_quick_learn, daemon=True).start()
                    elif msg in (0x101, 0x105):  # WM_KEYUP / WM_SYSKEYUP
                        self.ctrl_tilde_pressed = False
                    # raise SuppressException 冒泡至 SystemHook._handler → return 1 真正阻截 Windows 事件
                    raise SuppressException()

                # (2) 筆電免 Fn 專屬熱鍵：Alt + ~ (桌面反白文字重新修飾潤飾)
                if is_alt and not is_ctrl:
                    if msg in (0x100, 0x104):  # WM_KEYDOWN / WM_SYSKEYDOWN
                        if not getattr(self, 'alt_tilde_pressed', False):
                            self.alt_tilde_pressed = True
                            threading.Thread(target=self.trigger_rephrase, daemon=True).start()
                    elif msg in (0x101, 0x105):  # WM_KEYUP / WM_SYSKEYUP
                        self.alt_tilde_pressed = False
                    # raise SuppressException 冒泡至 SystemHook._handler → return 1 真正阻截 Windows 事件
                    raise SuppressException()

                # (3) 若按住 Shift（無 Ctrl/Alt），放行給系統輸入標準「~」波浪號
                if shift_down:
                    return True
                    
                if msg in (0x100, 0x104):  # WM_KEYDOWN / WM_SYSKEYDOWN
                    if not self.tilde_pressed:
                        self.tilde_pressed = True
                        self.tilde_down_time = time.time()
                        if not self.is_recording:
                            self._start_recording()
                        else:
                            self._stop_recording_and_process(trigger_type="Toggle Click (~)")
                elif msg in (0x101, 0x105):  # WM_KEYUP / WM_SYSKEYUP
                    down_time = getattr(self, 'tilde_down_time', 0.0)
                    self.tilde_pressed = False
                    self.tilde_down_time = 0.0
                    if self.is_recording and down_time > 0:
                        held_duration = time.time() - down_time
                        if held_duration >= 0.6:
                            self._stop_recording_and_process(trigger_type=f"Hold-to-Talk (~) {held_duration:.1f}s")
                should_suppress = True

            # 2. 165 is VK_RMENU (Right Alt)，擴充支援 ThinkPad/筆電 extended VK_MENU (18)
            else:
                is_right_alt_vk = (data.vkCode == 165) or (data.vkCode == 18 and (data.flags & 1))
                if is_right_alt_vk:
                    if msg in (0x100, 0x104):  # WM_KEYDOWN / WM_SYSKEYDOWN
                        if not self.alt_r_pressed:
                            self.alt_r_pressed = True
                            self.alt_r_down_time = time.time()
                            if not self.is_recording:
                                self._start_recording()
                            else:
                                self._stop_recording_and_process(trigger_type="Toggle Click (Right Alt)")
                    elif msg in (0x101, 0x105):  # WM_KEYUP / WM_SYSKEYUP
                        down_time = getattr(self, 'alt_r_down_time', 0.0)
                        self.alt_r_pressed = False
                        self.alt_r_down_time = 0.0
                        if self.is_recording and down_time > 0:
                            held_duration = time.time() - down_time
                            if held_duration >= 0.6:
                                self._stop_recording_and_process(trigger_type=f"Hold-to-Talk (Right Alt) {held_duration:.1f}s")
                    should_suppress = True
        except SuppressException:
            # SuppressException 必須冒泡到 SystemHook._handler → return 1 才能真正阻截 Windows 事件
            raise
        except Exception as e:
            import traceback
            safe_print(f"[_win32_filter Error] {traceback.format_exc()}")
            return True

        if should_suppress:
            # raise SuppressException 冒泡至 SystemHook._handler → return 1，真正向 Windows 阻截事件
            raise SuppressException()

        return True

    def on_press(self, key):
        try:
            if _is_shift(key):
                self.shift_pressed = True
            if _is_ctrl(key):
                self.ctrl_pressed = True
            if _is_alt(key):
                self.alt_pressed = True

            if _is_tilde(key):
                import ctypes
                user32 = ctypes.windll.user32
                real_ctrl = (user32.GetAsyncKeyState(0x11) & 0x8000) != 0
                real_alt = (user32.GetAsyncKeyState(0x12) & 0x8000) != 0
                if real_ctrl:
                    if not getattr(self, 'ctrl_tilde_pressed', False):
                        self.ctrl_tilde_pressed = True
                        threading.Thread(target=self.trigger_quick_learn, daemon=True).start()
                elif real_alt:
                    if not getattr(self, 'alt_tilde_pressed', False):
                        self.alt_tilde_pressed = True
                        threading.Thread(target=self.trigger_rephrase, daemon=True).start()
                elif not self.shift_pressed and not self.tilde_pressed:
                    self.tilde_pressed = True
                    self.tilde_down_time = time.time()
                    if not self.is_recording:
                        self._start_recording()
                    else:
                        self._stop_recording_and_process(trigger_type="Toggle Click (~)")

            elif _is_right_alt(key):
                # 若非 Windows 底層攔截環境之備援
                if not self.alt_r_pressed:
                    self.alt_r_pressed = True
                    self.alt_r_down_time = time.time()
                    if not self.is_recording:
                        self._start_recording()
                    else:
                        self._stop_recording_and_process(trigger_type="Toggle Click (Right Alt)")
        except Exception as e:
            print(f"[ERROR] on_press: {e}")

    def on_release(self, key):
        try:
            if _is_shift(key):
                self.shift_pressed = False
            if _is_ctrl(key):
                self.ctrl_pressed = False
            if _is_alt(key):
                self.alt_pressed = False
            if _is_tilde(key):
                self.ctrl_tilde_pressed = False
                self.alt_tilde_pressed = False
                down_time = getattr(self, 'tilde_down_time', 0.0)
                self.tilde_pressed = False
                if self.is_recording and down_time > 0:
                    held_duration = time.time() - down_time
                    if held_duration >= 0.6:
                        self._stop_recording_and_process(trigger_type=f"Hold-to-Talk (~) {held_duration:.1f}s")
            if _is_right_alt(key):
                down_time = getattr(self, 'alt_r_down_time', 0.0)
                self.alt_r_pressed = False
                if self.is_recording and down_time > 0:
                    held_duration = time.time() - down_time
                    if held_duration >= 0.6:
                        self._stop_recording_and_process(trigger_type=f"Hold-to-Talk (Right Alt) {held_duration:.1f}s")
        except Exception as e:
            print(f"[ERROR] on_release: {e}")

    def _watchdog_loop(self):
        """鍵盤鉤子守護線程：每 3 秒檢查 Listener 存活狀態，若異常停止則全自動自癒重啟"""
        while getattr(self, '_watchdog_running', False):
            time.sleep(3.0)
            try:
                if self.listener is None or not self.listener.is_alive():
                    safe_print("[Watchdog] ⚠️ 鍵盤監聽鉤子異常終止，全自動自癒重啟中...")
                    self.restart_listener()
            except Exception as e:
                safe_print(f"[Watchdog Error] {e}")

    def _elevate_listener_priority(self):
        """將鍵盤鉤子監聽線程優先權提升為 THREAD_PRIORITY_HIGHEST (2)，確保系統在極限高負載時仍即時響應 callback，物理杜絕逾時拔鉤"""
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenThread.restype = wintypes.HANDLE
            kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
            kernel32.SetThreadPriority.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            
            if hasattr(self.listener, 'native_id') and self.listener.native_id:
                h = kernel32.OpenThread(0x0020, False, self.listener.native_id)
                if h:
                    if kernel32.SetThreadPriority(h, 2):  # THREAD_PRIORITY_HIGHEST = 2
                        safe_print(f"[Priority] 鍵盤監聽線程 (TID={self.listener.native_id}) 優先權已成功提升為 THREAD_PRIORITY_HIGHEST (即時響應)")
                    else:
                        safe_print(f"[Priority] 提升線程優先權失敗: Error={kernel32.GetLastError()}")
                    kernel32.CloseHandle(h)
        except Exception as e:
            safe_print(f"[Priority] 鍵盤線程優先權提升失敗: {e}")

    def restart_listener(self):
        try:
            if self.listener:
                try:
                    self.listener.stop()
                except Exception:
                    pass
            self.listener = keyboard.Listener(
                on_press=self.on_press,
                on_release=self.on_release,
                win32_event_filter=self._win32_filter
            )
            self.listener.start()
            self._elevate_listener_priority()
            safe_print("[Watchdog] ✅ 鍵盤監聽鉤子已成功恢復運作！")
        except Exception as e:
            safe_print(f"[Watchdog] 重啟失敗: {e}")

    def start(self):
        self.listener = keyboard.Listener(
            on_press=self.on_press,
            on_release=self.on_release,
            win32_event_filter=self._win32_filter
        )
        self.listener.start()
        self._elevate_listener_priority()
        if hasattr(self, 'power_monitor') and self.power_monitor:
            self.power_monitor.start()
            
        # 啟動鍵盤鉤子守護線程 (Watchdog 自癒守門員)
        self._watchdog_running = True
        self._watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True)
        self._watchdog_thread.start()
        
        print("[Keyboard] Hotkey listener started:")
        print("  1. <~ 波浪鍵> 或 <右手邊 Alt> : 語音輸入主熱鍵 (支援單擊切換 / 長按放開雙模態，底層防失焦阻截)")
        print("  2. <Ctrl + ~>                 : 桌面極速糾錯教學與自適應學習 (重要性第二！)")
        print("  3. <Alt + ~>                  : 桌面反白文字重新修飾 (免 Fn、徹底根除飛航模式衝突)")

    def stop(self):
        self._watchdog_running = False
        if hasattr(self, 'power_monitor') and self.power_monitor:
            try:
                self.power_monitor.stop()
            except Exception:
                pass
        if hasattr(self, 'listener') and self.listener:
            try:
                self.listener.stop()
            except Exception:
                pass

