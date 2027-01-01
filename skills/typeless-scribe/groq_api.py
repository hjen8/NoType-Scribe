import os
import sys
from groq import Groq
from config_manager import (
    get_all_groq_keys, 
    get_current_groq_key, 
    rotate_groq_key,
    get_next_groq_key,
    get_all_gemini_keys,
    get_current_gemini_key,
    rotate_gemini_key,
    get_next_gemini_key,
    get_gemini_api_key,
    get_dedicated_gemini_audio_key,
    get_all_dedicated_gemini_audio_keys,
    get_next_dedicated_gemini_audio_key
)

# 短期口述記憶滑動視窗（保留近 3 分鐘內、同一前景 App 與同一視窗標題最近 3 句，換分頁/主題自動重置防串戲）
_recent_memory = []  # list of (timestamp, app_name, window_title, text)

def clear_recent_memory():
    _recent_memory.clear()
    safe_print("[Memory] 已手動清空短期口述記憶")

def record_recent_utterance(text: str, app_name: str = "", window_title: str = ""):
    import re
    import time
    clean = (text or "").strip()
    if not clean:
        return
    # 短期記憶防洗腦門檻：僅收錄去標點空白後 >= 6 字之完整語句，絕不將 2~5 字孤島短詞寫入記憶造成錯誤回音室
    core_len = len(re.sub(r'[\s，。！？、；：,.!?;:]+', '', clean))
    if core_len < 6:
        return
    now = time.time()
    app_key = (app_name or "").lower()
    title_key = (window_title or "").strip().lower()
    # 若同 App 切換了視窗/分頁標題，自動清除該 App 舊標題記憶防跨主題污染
    if app_key and title_key:
        _recent_memory[:] = [
            item for item in _recent_memory
            if not (item[1] == app_key and item[2] and item[2] != title_key)
        ]
    _recent_memory.append((now, app_key, title_key, clean[:40]))
    if len(_recent_memory) > 10:
        del _recent_memory[:-10]

def get_recent_context(app_name: str = "", window_sec: float = 180.0, max_items: int = 3, window_title: str = "") -> str:
    import time
    now = time.time()
    app_key = (app_name or "").lower()
    title_key = (window_title or "").strip().lower()
    if app_key and title_key:
        has_stale_title = any(
            item[1] == app_key and item[2] and item[2] != title_key
            for item in _recent_memory
        )
        if has_stale_title:
            _recent_memory[:] = [item for item in _recent_memory if item[1] != app_key]
            safe_print(f"[Memory] 偵測到切換分頁/視窗標題 ({app_key})，已自動重置短期記憶")
            return ""
    items = [
        txt for (ts, an, wt, txt) in _recent_memory
        if (now - ts) <= window_sec
        and (not app_key or an == app_key)
        and (not title_key or not wt or wt == title_key)
    ]
    if not items:
        return ""
    return "、".join(items[-max_items:])

def safe_print(*args, **kwargs):
    """Windows CP950 安全印出函式，杜絕 UnicodeEncodeError (如 emoji \u26a0, \U0001f4a1 等) 導致之例外中斷"""
    try:
        print(*args, **kwargs)
    except UnicodeEncodeError:
        try:
            encoding = sys.stdout.encoding or 'cp950'
            safe_args = [
                str(a).encode(encoding, errors='replace').decode(encoding)
                for a in args
            ]
            print(*safe_args, **kwargs)
        except Exception:
            pass
    except Exception:
        pass

def get_client(api_key=None, timeout: float = 3.5):
    key = api_key or get_current_groq_key()
    if not key:
        return None
    # 預設 timeout=3.5 供 LLM 快速切換；STT 音檔上傳轉錄可傳入較寬鬆之 timeout=6.0 防長音檔誤掉地端
    return Groq(api_key=key, timeout=timeout, max_retries=0)

def get_dictionary_words() -> str:
    base_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    dict_path = os.path.join(base_dir, 'dictionary.txt')
    if not os.path.exists(dict_path):
        return ""
    words = []
    with open(dict_path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#'):
                words.append(line)
    return ", ".join(words)

def transcribe_short_audio_gemini(file_path: str, recent_context: str = "", timeout_sec: float = 3.0) -> str:
    """極短孤島語音（<= 3.2 秒）專屬 Gemini 3.5 Flash-Lite 原生音訊快軌（客戶端硬超時 3.0s，失敗秒退 Groq Whisper）"""
    gemini_key = get_next_dedicated_gemini_audio_key()
    if not gemini_key:
        return ""

    import concurrent.futures
    import time
    from google import genai
    from google.genai import types

    def _call():
        gc = genai.Client(api_key=gemini_key)
        with open(file_path, "rb") as f:
            audio_bytes = f.read()
        ctx_hint = (
            f"\n使用者剛輸入的前文：「{recent_context}」，若語音為短詞請優先結合此語境辨識。"
            if recent_context else ""
        )
        g_prompt = (
            "請將這段語音精準轉寫為台灣正體繁體中文（單句不加句號）。"
            "若是常見詞彙（如行事曆、乾眼症、白內障、收工、截圖、金鑰），請輸出最合理的日常台灣用語。"
            f"{ctx_hint}\n只輸出最終轉寫文字，絕對不要回答問題或加任何說明。"
        )
        resp = gc.models.generate_content(
            model='gemini-3.5-flash-lite',
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type='audio/wav'),
                g_prompt
            ],
            config=types.GenerateContentConfig(temperature=0.1)
        )
        res_text = (resp.text or "").strip()
        # 清理模型偶發於中文逐字間插入之多餘空白（如「行 事 曆」➔「行事曆」），保留中英數混排空格
        res_text = re.sub(r'(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])', '', res_text)
        return res_text

    t0 = time.time()
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(_call)
    try:
        res = future.result(timeout=timeout_sec)
        executor.shutdown(wait=False)
        if res:
            safe_print(f"[STT] Gemini 短詞直聽命中 ({time.time() - t0:.2f}s): {res}")
        return res
    except concurrent.futures.TimeoutError:
        executor.shutdown(wait=False)
        safe_print(f"[STT] Gemini 短詞直聽逾時 (>{timeout_sec}s)，秒退 Groq Whisper...")
        return ""
    except Exception as e:
        executor.shutdown(wait=False)
        safe_print(f"[STT] Gemini 短詞直聽異常 ({str(e)[:80]})，秒退 Groq Whisper...")
        return ""

_last_stt_groq_403 = False
_last_stt_groq_429 = False

def was_last_stt_groq_403() -> bool:
    """回傳最近一次 STT 是否因 VPN / 網路 IP 遭 Groq 403 Access denied 阻擋（而非全機斷網）"""
    return _last_stt_groq_403

def was_last_stt_groq_429() -> bool:
    """回傳最近一次 STT 是否因 Groq 429 額度上限退回地端（網路正常，仍可走雲端 LLM 修飾）"""
    return _last_stt_groq_429

def transcribe_audio(file_path: str, return_meta: bool = False, recent_context: str = "", duration_sec: float = None):
    global _last_stt_groq_403, _last_stt_groq_429
    _last_stt_groq_403 = False
    _last_stt_groq_429 = False
    keys = get_all_groq_keys()
    
    # Whisper STT 自然語域 Prompt 策略：嚴禁放入人名（避免把一般路名/名詞拉偏成人名如「陳德祿」），人名全交由 LLM 層常駐還原
    base_whisper_prefix = "以下是台灣繁體中文的日常生活、工作記錄、教學筆記與科技對話。"
    if recent_context:
        clipped = ""
        for ch in reversed(recent_context):
            cand = ch + clipped
            if len(cand.encode('utf-8')) > 60:
                break
            clipped = cand
        prompt_text = f"{base_whisper_prefix}{clipped}" if clipped else base_whisper_prefix
    else:
        whisper_core = [
            "收工", "收信", "SOP", "Skill", "NoType",
            "截圖", "如截圖", "金鑰", "S磁碟", "波浪鍵", "爸爸葯", "心智圖"
        ]
        prompt_text = f"{base_whisper_prefix}常見詞：" + ", ".join(whisper_core)

    last_err = None
    # 1. 嘗試雲端 Groq Whisper（音檔上傳轉錄使用較寬鬆 timeout=6.0，並採 SOP-046 7-Key 輪替）
    if keys:
        for _ in range(max(1, len(keys))):
            client = get_client(timeout=6.0)
            if not client:
                break
            try:
                with open(file_path, "rb") as file:
                    transcription = client.audio.transcriptions.create(
                        file=(os.path.basename(file_path), file.read()),
                        model="whisper-large-v3",
                        prompt=prompt_text,
                        response_format="text",
                        language="zh"
                    )
                if len(keys) > 1:
                    rotate_groq_key()
                return (transcription, False) if return_meta else transcription
            except Exception as e:
                err_str = str(e)
                last_err = e
                # 若為 Prompt 過長或無效 Prompt 錯誤 (HTTP 400 invalid_prompt)，立即以極簡 Prompt 自動降級重試，絕不中斷辨識
                if "prompt" in err_str.lower() or "400" in err_str:
                    safe_print(f"[STT] Detected prompt issue ({err_str[:60]}), falling back to minimal prompt...")
                    try:
                        with open(file_path, "rb") as file:
                            transcription = client.audio.transcriptions.create(
                                file=(os.path.basename(file_path), file.read()),
                                model="whisper-large-v3",
                                prompt="這是一段繁體中文逐字稿。",
                                response_format="text",
                                language="zh"
                            )
                        return (transcription, False) if return_meta else transcription
                    except Exception as fallback_err:
                        last_err = fallback_err
                        safe_print(f"[STT] Minimal prompt fallback failed: {fallback_err}")
                
                # 若為 403 Access denied（典型 VPN/機房 IP 遭 Groq 封鎖），7 支 Key 全會同遭阻擋，立即跳出免浪費時間並標記供 Gemini 救場
                if "403" in err_str or "access denied" in err_str.lower():
                    _last_stt_groq_403 = True
                    safe_print(f"[STT] Groq 403 網路/VPN 阻擋，立即停止無效輪替並轉地端+Gemini 救場 ({err_str[:60]})")
                    break

                # 若為 429 額度上限，先嘗試同支 Key 的 whisper-large-v3-turbo 獨立配額，免直接掉地端
                if "429" in err_str or "rate_limit" in err_str.lower():
                    _last_stt_groq_429 = True
                    try:
                        safe_print("[STT] whisper-large-v3 達 429 上限，嘗試切換 whisper-large-v3-turbo...")
                        with open(file_path, "rb") as file:
                            transcription = client.audio.transcriptions.create(
                                file=(os.path.basename(file_path), file.read()),
                                model="whisper-large-v3-turbo",
                                prompt=prompt_text,
                                response_format="text",
                                language="zh"
                            )
                        if len(keys) > 1:
                            rotate_groq_key()
                        return (transcription, False) if return_meta else transcription
                    except Exception as turbo_err:
                        last_err = turbo_err
                        safe_print(f"[STT] whisper-large-v3-turbo 亦失敗 ({str(turbo_err)[:50]}...)")

                safe_print(f"[STT] Failed ({err_str[:40]}...), rotating key...")
                if len(keys) > 1:
                    rotate_groq_key()
                else:
                    break

    # 2. 雲端失敗或無網路時，觸發地端 Faster-Whisper 極限備援 (Local Faster-Whisper Fallback)
    safe_print(f"[STT Fallback] ⚠️ 雲端語音辨識不可用 ({last_err or '無有效 API Key'})，無縫啟動地端 Faster-Whisper 備援...")
    try:
        from local_transcribe import local_transcriber
        local_text = local_transcriber.transcribe(file_path, prompt=prompt_text)
        if local_text and local_text.strip():
            safe_print("[STT Fallback] ✅ 地端語音辨識成功！")
            return (local_text, True) if return_meta else local_text
    except Exception as local_err:
        safe_print(f"[STT Fallback] 地端語音辨識亦發生異常: {local_err}")

    # 若地端亦失敗，再拋出詳細異常
    if not keys:
        raise ValueError("NEED_KEY: 缺少 GROQ_API_KEY，且地端備援未能處理。")
    err_msg = str(last_err)
    if "401" in err_msg or "invalid_api_key" in err_msg:
        raise ValueError("NEED_KEY: Groq API Key 無效，請檢查設定。")
    elif "429" in err_msg or "rate_limit" in err_msg:
        raise RuntimeError("💡 NoType 提示：Groq 每日額度已達上限 (429)，請稍候再試。")
    raise last_err

_cached_models = []
_model_penalties = {}  # {model_name: penalty_until_timestamp}
_key_model_penalties = {}  # {(key_prefix, model_name): penalty_until_timestamp}
_gemini_flash_penalty_until = 0.0

def _parse_groq_penalty_duration(err_str: str) -> int:
    """解析 Groq 429/timeout 冷卻秒數：RPD/TPD 每日上限冷卻 15 分鐘以上，一般 TPM/RPM 冷卻 60 秒"""
    low = (err_str or "").lower()
    is_daily = (
        "requests per day" in low or "rpd" in low
        or "tokens per day" in low or "tpd" in low
    )
    if is_daily:
        penalty = 900  # 預設 15 分鐘（避免每 60 秒空轉重撞 7 支 Key）
        m = re.search(r'try again in\s*(?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?', low)
        if m:
            hrs = float(m.group(1)) if m.group(1) else 0
            mins = float(m.group(2)) if m.group(2) else 0
            secs = float(m.group(3)) if m.group(3) else 0
            parsed = hrs * 3600 + mins * 60 + secs
            if parsed > 0:
                penalty = int(max(300, min(parsed + 10, 3600)))
        return penalty
    return 60

def penalize_key_model(api_key: str, model_name: str, duration: int = 60):
    """細粒度冷卻特定 (API Key, 模型) 組合，保留同一把 Key 上其他尚未耗盡的模型（例如 gpt-oss-120b）"""
    import time
    kp = (api_key or "")[:14]
    _key_model_penalties[(kp, model_name)] = time.time() + duration
    safe_print(f"[Groq] ({kp}..., {model_name}) 已冷卻 {duration} 秒，自動跳過避免無效 429")

def is_key_model_penalized(api_key: str, model_name: str) -> bool:
    import time
    kp = (api_key or "")[:14]
    return _key_model_penalties.get((kp, model_name), 0) > time.time()

def penalize_model(model_name: str, duration: int = 60):
    """將遭遇 429、超時或異常的模型暫時打入冷宮降權，優先由其他高速模型接替 (Groq TPM 為 1 分鐘滾動窗口，預設處罰 60 秒)"""
    import time
    _model_penalties[model_name] = time.time() + duration
    safe_print(f"[Groq] 模型 {model_name} 已列入降權處罰名單，{duration} 秒內不作第一首選")

def get_active_chat_models(client, force_refresh=False) -> list:
    global _cached_models
    import time
    now = time.time()
    
    preferred_order = [
        "qwen/qwen3.8-27b",          # 實測 0.25s 極速，中文繁體能力極佳且配額充裕
        "llama-3.3-70b-versatile",   # 70B 旗艦 (若帳號開放即納入前線)
        "llama-3.1-8b-instant",      # 8B 極速 (若帳號開放即納入前線)
        "openai/gpt-oss-120b",       # 0.8s 備援，大容量配額
        "groq/compound",
        "groq/compound-mini",
        "openai/gpt-oss-20b"         # 降至末端備援 (TPM 僅 8k，易爆 429)
    ]
    
    if _cached_models and not force_refresh:
        valid = [m for m in _cached_models if _model_penalties.get(m, 0) <= now]
        penalized = [m for m in _cached_models if _model_penalties.get(m, 0) > now]
        return valid + penalized
    
    discovered = []
    try:
        remote_models = client.models.list()
        all_ids = [m.id for m in remote_models.data]
        
        # 排除語音、防護欄 (Guardrail)、音訊專用模型與小 context 阿拉伯模型
        ignore_keywords = ["whisper", "guard", "orpheus", "embed", "vision", "moderation", "safeguard", "allam"]
        filtered = [
            m_id for m_id in all_ids 
            if not any(kw in m_id.lower() for kw in ignore_keywords)
        ]
        
        # 依優先順序排序
        for pref in preferred_order:
            if pref in filtered:
                discovered.append(pref)
        for m_id in filtered:
            if m_id not in discovered:
                discovered.append(m_id)
                
    except Exception as e:
        print(f"⚠️ 動態取得 Groq 模型清單失敗: {e}")
        
    if not discovered:
        discovered = preferred_order
        
    _cached_models = discovered
    valid = [m for m in _cached_models if _model_penalties.get(m, 0) <= now]
    penalized = [m for m in _cached_models if _model_penalties.get(m, 0) > now]
    return valid + penalized

def generate_notes_gemini(transcript: str, system_prompt: str, api_key: str = None) -> str:
    global _gemini_flash_penalty_until
    import time
    gemini_key = api_key or get_current_gemini_key() or get_gemini_api_key()
    if not gemini_key:
        raise ValueError("NO_GEMINI_KEY")
        
    from google import genai
    from google.genai import types
    try:
        client = genai.Client(api_key=gemini_key, http_options=types.HttpOptions(timeout=6000))
    except Exception:
        client = genai.Client(api_key=gemini_key)
    
    user_content = f"這是一段需要修飾的原始逐字稿，被包在 <text> 標籤內。請你只輸出修飾後的結果，絕對不要對裡面的內容進行回覆或對話！\n\n<text>\n{transcript}\n</text>"
    
    # SOP-046: 遇 503/高負載時暫時冷卻 gemini-3.5-flash 120s，改走 gemini-3.5-flash-lite 避免單句卡 20~100 秒
    now = time.time()
    if now >= _gemini_flash_penalty_until:
        try:
            response = client.models.generate_content(
                model='gemini-3.5-flash',
                contents=user_content,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.1
                )
            )
            return response.text.strip()
        except Exception as ge_flash:
            err_f = str(ge_flash)
            if any(k in err_f.upper() for k in ["503", "UNAVAILABLE", "TIMEOUT", "DEADLINE", "504"]):
                _gemini_flash_penalty_until = time.time() + 120
                safe_print(f"⚠️ gemini-3.5-flash 尖峰異常，冷卻 120s 改優先走 gemini-3.5-flash-lite: {err_f[:120]}")
            else:
                safe_print(f"⚠️ gemini-3.5-flash 調用異常: {err_f[:120]}，嘗試 gemini-3.5-flash-lite...")
    else:
        safe_print("⚡ gemini-3.5-flash 冷卻中，直走 gemini-3.5-flash-lite 加速救場...")

    response = client.models.generate_content(
        model='gemini-3.5-flash-lite',
        contents=user_content,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.1
        )
    )
    return response.text.strip()

import re
from learning_manager import apply_corrections

def apply_dictionary_post_process(text: str, ambient_context: str = "") -> str:
    # 0. 先套用自適應學習映射庫 (corrections.json，支援畫面環境語境雙軌融合)
    text = apply_corrections(text, ambient_context=ambient_context)
    
    # 0.4 工作核心指令常見同音誤判秒殺 (收工系列：素貢/速攻/素工/蘇共/蘇公/塑工/速工/收公/手公/樹公)
    command_homophones = {
        "素貢": "收工",
        "速攻": "收工",
        "素工": "收工",
        "蘇共": "收工",
        "蘇公": "收工",
        "塑工": "收工",
        "速工": "收工",
        "收公": "收工",
        "手公": "收工",
        "樹公": "收工",
    }
    for wrong, right in command_homophones.items():
        text = text.replace(wrong, right)

    # 0.45 孤島工作指令物理轉正（單獨出現時無論有無標點，100% 確保為「收工」）
    clean_strip = text.strip()
    if clean_strip in ["素貢", "素貢。", "速攻", "速攻。", "素工", "素工。", "蘇共", "蘇共。", "蘇公", "蘇公。", "塑工", "塑工。", "速工", "速工。", "收公", "收公。", "手公", "手公。", "樹公", "樹公。"]:
        text = "收工" if not text.endswith(("。", "！", "？")) else "收工" + text[-1]

    # 0.5 親友與學生人名常見同音誤判物理加固 (0 毫秒物理兜底，徹底杜絕同音漏網之魚)
    name_homophones = {
        "佩雲": "霈沄",
        "陳佩雲": "陳霈沄",
        "雨昕": "語昕",
        "陳雨昕": "陳語昕",
        "懷密": "懷敏",
        "懷米": "懷敏",
        "懷民": "懷敏",
        "信之": "杏枝",
        "性之": "杏枝",
        "幸之": "杏枝",
        "杏之": "杏枝",
        "信枝": "杏枝",
        "性枝": "杏枝",
        "五百": "武柏",
        "武伯": "武柏",
        "佩琪": "佩琦",
        "配期": "佩琦",
        "沛琪": "佩琦",
        "五正": "武正",
        "武政": "武正",
        "正弘": "政弘",
        "鎮弘": "政弘",
        "政宏": "政弘",
        "拨浪鍵": "波浪鍵",
        "撥浪鍵": "波浪鍵",
        "波浪建": "波浪鍵",
    }
    for wrong, right in name_homophones.items():
        text = text.replace(wrong, right)

    # 0.6 專屬名詞孤島物理兜底（當單獨出現時保障「爸爸葯」不被誤寫為「爸爸要」）
    clean_strip = text.strip()
    if clean_strip in ["爸爸要", "爸爸要。", "爸爸要！", "爸爸要？"]:
        text = "爸爸葯"
    
    # 0.7 電腦截圖指令與短語同音誤判秒殺 (入解圖/無戒圖/無截圖/入戒徒 -> 如截圖)
    screenshot_homophones = {
        "入解圖一": "如截圖一",
        "入解圖二": "如截圖二",
        "入解圖三": "如截圖三",
        "入解圖": "如截圖",
        "無戒圖醫": "如截圖一",
        "無戒圖一": "如截圖一",
        "無戒圖二": "如截圖二",
        "無戒圖": "如截圖",
        "無截圖一": "如截圖一",
        "無截圖二": "如截圖二",
        "無截圖": "如截圖",
        "入戒圖一": "如截圖一",
        "入戒圖": "如截圖",
        "入戒徒": "如截圖",
    }
    for wrong, right in screenshot_homophones.items():
        text = text.replace(wrong, right)
    
    custom_words = get_dictionary_words()
    if not custom_words:
        return text
        
    words = [w.strip() for w in custom_words.split(', ') if w.strip()]
    
    # 1. 繁簡/異體字與台灣在地慣用語硬性校正 (物理保險層)
    taiwan_lexicon = {
        "復盤": "覆盤",
        "視頻": "影片",
        "軟件": "軟體",
        "硬件": "硬體",
        "網絡": "網路",
        "服務器": "伺服器",
        "打印": "列印",
        "默認": "預設",
        "登錄": "登入",
        "激活": "啟用",
        "鏈接": "連結",
        "激光": "雷射",
        "高清": "高畫質",
        "內存": "記憶體",
        "進程": "行程",
        "S 詞疊": "S磁碟",
        "S詞疊": "S磁碟",
        "詞疊": "磁碟",
        "磁疊": "磁碟",
        "刺碟": "磁碟",
        "S 疊": "S碟",
        "S疊": "S碟",
        "SDA": "S碟",
        "竹選單": "主選單",
        "金要": "金鑰",
        "金藥": "金鑰",
        "漢林": "翰林",
        "獎益": "講義",
        "教牌名": "各版本",
        "教師懷敏": "教師本",
        "更號": "根號",
        "多項是": "多項式",
        "借時": "屆時",
        "賬號": "帳號",
        "記賬": "記帳",
        "結賬": "結帳",
        "字本": "治本",
        "字標": "治標",
        "此對": "詞對",
        "詞隊": "詞對",
        "磁隊": "詞對",
        "磁組": "詞組",
        "常住程式": "常駐程式",
        "站高一段落": "暫告一段落",
        "站告一段落": "暫告一段落",
        "站告": "暫告",
        "代辦事項": "待辦事項",
        "代辦清單": "待辦清單",
        "代辦工作": "待辦工作",
        "代辦任務": "待辦任務",
        "代辦日程": "待辦日程",
    }
    for mainland, tw in taiwan_lexicon.items():
        text = text.replace(mainland, tw)
    # 數字量詞同音口誤微整與中英數排版 (例如 2字本 -> 2 治本、1字標 -> 1 治標)
    text = re.sub(r'(\d+)\s*(?:字本|治本)', r'\1 治本', text)
    text = re.sub(r'(\d+)\s*(?:字標|治標)', r'\1 治標', text)
    # 防重複前綴替換 (避免將已轉為「演算法」的詞再度替換為「演演算法」)
    text = re.sub(r'(?<!演)算法', '演算法', text)
    
    # 1.5 常見電腦操作語境同音字修正 (例如「這個城市能夠...」->「這個程式能夠...」)
    text = re.sub(r'這個城市(?=能夠|可以|會|跑|執行|運作|軟體)', '這個程式', text)
    text = re.sub(r'(寫|執行|重啟|啟動|常駐|關閉|我們的)城市', r'\1程式', text)
    
    # 2. 專屬英數字詞彙大小寫強制校正 (例如 skill -> Skill, sop -> SOP)
    for w in words:
        if re.match(r'^[A-Za-z0-9_.\-]+$', w):
            # 確保單詞或邊界比對
            pattern = re.compile(rf'(?<![A-Za-z0-9]){re.escape(w)}(?![A-Za-z0-9])', re.IGNORECASE)
            text = pattern.sub(w, text)
            
    return text

def generate_notes(transcript: str, on_model_switch=None, app_mode: str = 'general', ambient_context: str = "", recent_context: str = "", prefer_gemini_only: bool = False) -> str:
    groq_keys = get_all_groq_keys()
    
    # 0. 快速指令先行轉正 (若 STT 直接命中指令同音誤判，先行轉正避免 LLM 腦補)
    cmd_fast = {
        "素貢": "收工", "速攻": "收工", "素工": "收工", "蘇共": "收工",
        "蘇公": "收工", "塑工": "收工", "速工": "收工", "收公": "收工",
        "手公": "收工", "樹公": "收工",
        "拨浪鍵": "波浪鍵", "撥浪鍵": "波浪鍵", "波浪建": "波浪鍵",
        "入解圖一": "如截圖一", "入解圖二": "如截圖二", "入解圖": "如截圖",
        "無戒圖醫": "如截圖一", "無戒圖一": "如截圖一", "無戒圖": "如截圖",
        "無截圖一": "如截圖一", "無截圖": "如截圖", "入戒圖一": "如截圖一",
        "入戒圖": "如截圖", "入戒徒": "如截圖",
        "肝炎症": "乾眼症", "形式例": "行事曆", "形式力": "行事曆", "行事例": "行事曆",
        "戴眼酒": "待研究", "戴飲酒": "待研究", "待營救": "待研究", "待燕舊": "待研究",
        "收細": "收信", "收戲": "收信",
        "時薪銀": "石星瑩", "時新銀": "石星瑩",
        "時心癮": "石星瑩", "時性營": "石星瑩", "時薪營": "石星瑩", "時新營": "石星瑩", "時星營": "石星瑩", "石心營": "石星瑩",
        "時永癮": "石詠瑩", "時勇營": "石詠瑩", "時詠營": "石詠瑩", "時泳營": "石詠瑩", "實永營": "石詠瑩", "石永營": "石詠瑩", "石泳營": "石詠瑩",
        "心癮": "星瑩", "永癮": "詠瑩",
        "新字圖": "心智圖", "新製圖": "心智圖", "心字圖": "心智圖", "新智圖": "心智圖",
        "心志圖": "心智圖", "新志圖": "心智圖", "星智圖": "心智圖", "薪智圖": "心智圖", "心製圖": "心智圖",
        "以表版": "儀表板", "以表板": "儀表板", "儀表版": "儀表板"
    }
    for wrong, right in cmd_fast.items():
        transcript = transcript.replace(wrong, right)
    if transcript.strip() in ["素貢", "速攻", "素工", "蘇共", "蘇公", "塑工", "速工", "收公", "手公", "樹公"]:
        transcript = "收工"
    
    system_prompt = (
        "你是『語音辨識逐字稿修飾助理』，不是聊天機器人。\n"
        "任務要求：\n"
        "1. 【標點與同音自癒】：加正確繁體標點。★主動依全句上下文邏輯大膽修正同音錯字（如：漢林➔翰林、獎益➔講義、教牌名➔各版本、金要/金藥➔金鑰、註意➔注意、校期➔效期、形式例/形式力➔行事曆、對話問亂➔對話紊亂、大蕩雞➔當機、入解圖➔如截圖），勿照抄荒謬錯字。\n"
        "2. 【長文智慧分段與條列】：短句保持單行自然流暢；長篇語音含多項重點、待辦、清單或步驟時，主動進行邏輯分段並以 1. 2. 3. 垂直條列整理。\n"
        "3. 【單句無句號】：單一短句（無逗號等斷句）結尾不加句號；兩句以上正常加句號。\n"
        "4. 【數字單位】：數值、年份、百分比、金額、度量衡轉半形數字（如 250 元、80%、3.5 公分）。\n"
        "5. 【中英空格】：中文與英數間留空白（如『使用 Python 腳本』、『第 3 階段』）。\n"
        "6. 【去贅字與口吃】：濾除發語停頓詞（嗯、啊、呃、那個、就是說）及結巴重複，★嚴禁誤刪承接詞『然後』。\n"
        "7. 【專有名詞原樣】：『最高SOP』、『專案SOP』、『Skill』必須保持原字含大寫，嚴禁翻譯或加括號解釋。\n"
        "8. 【連音縫合與改口修剪】：連音脫落依語意補全；遇『啊不對/更正/改為/我是說/算了』拋棄前半段錯語只留最終確認並移除標記詞。\n"
        "9. 【臺灣正體與真實地名】：100% 台灣正體慣用語（影片、軟體、硬體、網路、記憶體、螢幕、伺服器、連結、列印、預設、登入、啟用、演算法、雷射），禁簡體；遇台灣真實地名、路名、縣市與捷運／車站名之同音誤寫，須依台灣地理交通常識主動修正為真實存在名稱。\n"
        "10. 【指令與教材專詞】：收工、S磁碟/S碟、主選單、金鑰、上限、記到/記入、波浪鍵(~)、截圖/如截圖、翰林、講義、教師本/教用本(勿誤改成人名)。\n"
        "11. 【雙向消歧義】：全對/全隊、中點/終點、人名/人民、程式/城市、做/作、在/再、及/即、度/渡。\n"
        "12. 【爸爸要 vs 爸爸葯】：『爸爸葯』代表父親藥品；單獨出現或作名詞受詞（拿爸爸要/爸爸要吃完了）改為『爸爸葯』，接明確動作動詞（爸爸要出門）保留『爸爸要』。\n"
        "【嚴格禁止】：不可回答問題、不可對話、不可輸出空白！使用者說什麼就修飾輸出什麼。若語境涉及教學或電腦操作，請依台灣教育與軟體慣用語修飾。"
    )
    
    # 提取人名與專科詞庫，改採動態命中篩選（大幅瘦身 Token，防止注意力稀釋與靜默 429 降級）
    name_words = []
    other_words = []
    try:
        import dictionary_manager
        hierarchy = dictionary_manager.load_hierarchy()
        for cat in hierarchy:
            cat_name = cat.get("name", "")
            words = cat.get("words", [])
            if any(k in cat_name for k in ["人名", "親友", "家人", "學生"]):
                for w in words:
                    if w not in name_words:
                        name_words.append(w)
            else:
                for w in words:
                    if w not in other_words:
                        other_words.append(w)
    except Exception:
        pass

    # 家人/親友/學生/同事人名全量常駐（~31 詞僅 ~65 tokens），避免同音全字錯（如 時薪銀/新贏 ➔ 石星瑩/星瑩）因字面零交集被誤濾
    anchor_words = [
        "爸爸葯", "翰林", "講義", "龍騰", "NoType", "SOP", "Skill", "收信", "心智圖"
    ]
    dynamic_words = list(anchor_words)
    search_pool = f"{transcript} {ambient_context or ''} {recent_context or ''}"
    search_pool_lower = search_pool.lower()
    matched_extra = []
    for w in other_words:
        if w in dynamic_words or w in name_words:
            continue
        if re.fullmatch(r'[A-Za-z0-9_.\-\s]+', w):
            if w.lower() in search_pool_lower:
                matched_extra.append(w)
        else:
            if any(ch in search_pool for ch in w if ch.strip()):
                matched_extra.append(w)
    dynamic_words.extend(matched_extra[:25])

    if name_words:
        names_str = ", ".join(name_words)
        system_prompt += (
            f"\n\n【常用家人與學生人名（高優先）】：[{names_str}]\n"
            f"凡呼叫姓名、人稱稱謂或與人互動語境，遇同音異字（如『新贏/心癮➔星瑩』、『永癮➔詠瑩』、『時薪銀/時新銀/時性營/時心癮➔石星瑩』、『時勇營/時永癮/石泳營➔石詠瑩』）請優先還原為上列正確人名；"
            f"但在教材書籍物品或一般常用詞語境（如『教師本』、『時薪 200 元』、『重新贏得』）嚴禁硬改成人名！"
        )

    if dynamic_words:
        words_str = ", ".join(dynamic_words)
        system_prompt += (
            f"\n\n【參考專詞】：[{words_str}]\n"
            f"遇同音異字或大小寫差異請修正為規範寫法，只輸出純文字修飾結果。"
        )
        
    # 依當前前景視窗 App 模式動態微調修飾風格 (App-Aware Dynamic Tone Adaptation)
    app_tone_instructions = {
        "chat": (
            "\n\n【目前應用情境：即時通訊社交軟體 (LINE / 微信 / Discord)】：\n"
            "使用者正在傳送私訊或群組聊天。輸出語氣請保持『親切口語、自然輕鬆、明快通暢』；"
            "適度保留自然口語語助詞（如：好喔、收到、哈哈、沒問題），標點符號自然簡約，切忌過度嚴肅或八股公文腔！"
        ),
        "email": (
            "\n\n【目前應用情境：商務電子郵件 / 團隊協作 (Outlook / Teams / Slack)】：\n"
            "使用者正在撰寫商務訊息或正式電子郵件。輸出語氣請保持『專業得體、禮貌規範、文法嚴謹』；"
            "具備商務溝通禮儀，標點符號規範清晰。"
        ),
        "doc": (
            "\n\n【目前應用情境：文件編輯與教材筆記 (Word / PowerPoint / Obsidian / Notion)】：\n"
            "使用者正在編寫教材、講義或深度專題筆記。請保持『嚴謹專業與結構清晰』風格；"
            "若內容涉及教學論述、項目條列或待辦事項，請積極排版，保持段落層次分明。"
        ),
        "code": (
            "\n\n【目前應用情境：軟體開發與終端環境 (VS Code / Terminal / CMD)】：\n"
            "使用者正在進行程式開發或系統指令操作。請以『英文專有名詞與代碼精確性』為最高原則；"
            "函式名、變數名、Git 指令等絕對不隨意翻譯，保持排版精簡乾淨。"
        ),
        "general": ""
    }
    system_prompt += app_tone_instructions.get(app_mode, "")
    
    # 輪替 Groq Key 與模型清單（細粒度跳過已達 RPD/TPD 冷卻之 (Key, 模型)，優先保留高智商模型，全冷卻則即時切換同 Pool 次級可用模型）
    last_err = None
    orig_strip = (transcript or "").strip()
    def _strip_leaked_prefix(out_text: str) -> str:
        t = (out_text or "").strip()
        t = re.sub(r'<\/?text>', '', t).strip()
        # 防止 Whisper/LLM 把提示詞標籤「前文」外洩為正文
        if t and not orig_strip.startswith("前文"):
            t = re.sub(r'^前文[：:\s]*', '', t).strip()
        return t

    if groq_keys and not prefer_gemini_only:
        seed_key = get_current_groq_key()
        try:
            start_idx = groq_keys.index(seed_key)
        except ValueError:
            start_idx = 0
        ordered_keys = groq_keys[start_idx:] + groq_keys[:start_idx]

        # 取得可用模型清單（優先用未被冷卻的 Key 探測）
        probe_client = get_client(api_key=ordered_keys[0])
        models_to_try = get_active_chat_models(probe_client) if probe_client else []

        # 準備共用 user_content
        user_content = f"這是一段需要修飾的原始逐字稿，被包在 <text> 標籤內。請你只輸出修飾後的結果，絕對不要對裡面的內容進行回覆或對話！\n\n<text>\n{transcript}\n</text>"
        if ambient_context:
            try:
                from screen_context import extract_ambient_keywords
                kws = extract_ambient_keywords(ambient_context, max_words=12)
                if kws:
                    user_content += f"\n\n（當前螢幕焦點視窗背景熱詞：{'、'.join(kws)}。若口述涉及同音名詞或概念，請優先參考此語境消歧義）"
            except Exception:
                pass
        if recent_context:
            user_content += f"\n\n（使用者剛輸入的前幾句內容：「{recent_context}」。若本句為孤島短詞或含同音錯字，請優先結合此主題語境修正為合理台灣常用詞）"

        # 模型優先（外層），Key 輪替（內層）：先讓所有未冷卻 Key 跑旗艦 qwen，全滿才秒切所有未冷卻 Key 的次級 gpt-oss-120b
        for idx, model_name in enumerate(models_to_try):
            call_kwargs = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content}
                ],
                "temperature": 0.1,
            }
            # Qwen 為非推理模型只需 350 tokens；GPT-OSS 為推理模型，必須搭配 reasoning_effort='low' 將內部思考壓縮至 ~35 tokens，並配置 max_tokens=500 確保完整輸出且守護 8k TPM
            if "gpt-oss" in model_name.lower():
                call_kwargs["max_tokens"] = 500
                call_kwargs["reasoning_effort"] = "low"
            elif "qwen" in model_name.lower():
                call_kwargs["max_tokens"] = 350
            else:
                call_kwargs["max_tokens"] = 400

            # 若其他共享 Key 已因 429 進入冷卻，優先將互動保底專線 (gsk_qGeH...) 排在最前，減少無效重探延遲
            model_keys = ordered_keys
            if len(ordered_keys) > 1 and any(is_key_model_penalized(pk, model_name) for pk in ordered_keys):
                protected_keys = [pk for pk in ordered_keys if pk.startswith("gsk_qGeH") and not is_key_model_penalized(pk, model_name)]
                if protected_keys:
                    model_keys = protected_keys + [pk for pk in ordered_keys if pk not in protected_keys]

            for k in model_keys:
                if is_key_model_penalized(k, model_name):
                    continue
                client = get_client(api_key=k)
                if not client:
                    continue
                try:
                    completion = client.chat.completions.create(**call_kwargs)
                    raw_res = _strip_leaked_prefix(completion.choices[0].message.content)
                    if raw_res:
                        if len(groq_keys) > 1:
                            rotate_groq_key()
                        return apply_dictionary_post_process(raw_res, ambient_context=ambient_context)
                    else:
                        safe_print(f"⚠️ 模型 {model_name} 輸出空字串，嘗試下一個...")
                        continue
                except Exception as e:
                    err_str = str(e)
                    safe_print(f"⚠️ 模型 {model_name} ({k[:10]}...) 執行失敗: {err_str[:220]}")
                    last_err = e
                    if "404" in err_str or "model_not_found" in err_str:
                        safe_print(f"🔄 偵測到模型 {model_name} 已下架，重新探索最新模型...")
                        get_active_chat_models(client, force_refresh=True)
                        break
                    elif "429" in err_str or "rate_limit" in err_str.lower() or "timeout" in err_str.lower():
                        penalty_duration = _parse_groq_penalty_duration(err_str)
                        penalize_key_model(k, model_name, duration=penalty_duration)
                        continue
                    elif "401" in err_str or "invalid_api_key" in err_str.lower():
                        penalize_key_model(k, model_name, duration=1800)
                        continue
                    elif "403" in err_str or "access denied" in err_str.lower():
                        # VPN/IP 封鎖：立即跳出不空轉
                        break
                    continue

    # 若 Groq 全部失敗或無 Key，嘗試啟動方案 C：Gemini 雙保險備援 (SOP-046 多金鑰跨帳號輪替矩陣，上限 2 組防尖峰連卡)
    gemini_keys = get_all_gemini_keys()
    if gemini_keys:
        for _ in range(min(len(gemini_keys), 2)):
            try:
                curr_k = get_current_gemini_key()
                safe_print(f"🔄 啟動 Gemini 雙保險備援修飾 (Key: {curr_k[:10]}...)...")
                res = _strip_leaked_prefix(generate_notes_gemini(transcript, system_prompt, api_key=curr_k))
                if res and res.strip():
                    rotate_gemini_key()  # SOP-046: 成功調用後輪替，保持跨帳 1:1 交錯
                    return apply_dictionary_post_process(res.strip(), ambient_context=ambient_context)
                else:
                    safe_print("⚠️ Gemini 備援回傳空字串，輪替下一組金鑰...")
                    rotate_gemini_key()
            except Exception as ge:
                safe_print(f"⚠️ Gemini 備援金鑰失敗: {str(ge)[:160]}，依 SOP-046 輪替下一組金鑰...")
                rotate_gemini_key()
            
    # 若完全沒有設定 Key
    if not groq_keys and not gemini_key:
        raise ValueError("NEED_KEY: 尚未設定 API Key，請在彈出的設定視窗中貼上金鑰。")
        
    # 若在線模型皆未回傳非空字串（無拋出例外），啟動極限物理保險回退至原始逐字稿
    if not last_err and transcript and transcript.strip():
        safe_print("⚠️ 所有在線模型皆未產出非空文字，自動降級使用原始逐字稿保險")
        return apply_dictionary_post_process(transcript.strip(), ambient_context=ambient_context)
        
    err_msg = str(last_err)
    if "429" in err_msg or "rate_limit" in err_msg:
        raise RuntimeError("💡 NoType 提示：Groq 每日額度已達上限 (429)，請稍候 10 分鐘再試。")
    elif "401" in err_msg or "invalid_api_key" in err_msg:
        raise ValueError("NEED_KEY: API Key 無效，請在彈出的設定視窗中檢查金鑰。")
    else:
        raise RuntimeError(f"⚠️ 服務異常: {err_msg[:60]}")
