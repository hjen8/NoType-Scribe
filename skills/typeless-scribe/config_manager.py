import json
import os
import sys

# 使用絕對路徑，確保開機啟動或打包為免安裝版 (PyInstaller) 時，都能正確讀寫同目錄之 config.json
BASE_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
API_LEASE_FILE = r"E:\AI_Work\TOOLs\api_lease.json"

_current_key_idx = 0
_lease_cache = {"mtime": None, "data": None}


def _load_api_lease() -> dict:
    """輕量級讀取全機 API 租約檔 (以 mtime 快取，無變更時零磁碟 I/O 負擔)"""
    try:
        if not os.path.exists(API_LEASE_FILE):
            return {}
        mtime = os.path.getmtime(API_LEASE_FILE)
        if _lease_cache["mtime"] == mtime and _lease_cache["data"] is not None:
            return _lease_cache["data"]
        with open(API_LEASE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _lease_cache["mtime"] = mtime
            _lease_cache["data"] = data
            return data
    except Exception:
        if isinstance(_lease_cache.get("data"), dict):
            return _lease_cache["data"]
    return {}


def _extract_patterns(entry: dict) -> list:
    patterns = []
    if not isinstance(entry, dict):
        return patterns
    for single_field in ("key", "key_prefix"):
        val = entry.get(single_field)
        if isinstance(val, str) and val.strip():
            patterns.append(val.strip())
    for list_field in ("keys", "key_prefixes"):
        vals = entry.get(list_field)
        if isinstance(vals, list):
            for v in vals:
                if isinstance(v, str) and v.strip():
                    patterns.append(v.strip())
    return patterns


def _matches_any(key: str, patterns: list) -> bool:
    for p in patterns:
        if key == p or key.startswith(p):
            return True
    return False


def _parse_lease_dt(raw: str):
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(s[:len(fmt) + 2].strip(), fmt)
        except Exception:
            continue
    try:
        return datetime.datetime.fromisoformat(raw.strip().replace("Z", ""))
    except Exception:
        return None


def _is_lease_busy_active(entry: dict, lease_updated_at: str, max_hours: float = 48.0) -> bool:
    """判斷 busy 租約是否仍有效，避免他專案忘記改回 idle 造成永久鎖死"""
    note = str(entry.get("note", ""))
    # 1. 若備註已明確標示釋放/歸庫/完工，視為已歸還
    if any(kw in note for kw in ("完工釋放", "已釋放", "已歸庫", "釋放回")):
        return False

    now = datetime.datetime.now()
    # 2. 若有明確 expires_at，逾時即自動歸庫
    expires_raw = entry.get("expires_at")
    exp_dt = _parse_lease_dt(expires_raw) if expires_raw else None
    if exp_dt is not None:
        return now < exp_dt

    # 3. 若無 expires_at，則以 updated_at 超過 max_hours（預設 48 小時）視為疑似遺忘釋放而自動解鎖
    ref_raw = entry.get("updated_at") or lease_updated_at
    ref_dt = _parse_lease_dt(ref_raw) if ref_raw else None
    if ref_dt is not None and (now - ref_dt).total_seconds() > max_hours * 3600:
        return False

    return True


def _filter_keys_by_lease(keys: list, provider: str) -> list:
    """SOP-046 程式化自動禮讓：避開其他專案標記為 busy 的金鑰，同時永久保護保底專線且防逾期鎖死"""
    if not keys:
        return []
    lease = _load_api_lease()
    if not lease:
        return keys

    lease_updated_at = str(lease.get("updated_at", ""))
    try:
        max_hours = float(lease.get("rules", {}).get("auto_expire_hours", 48))
    except Exception:
        max_hours = 48.0

    protected_patterns = []
    raw_protected = lease.get("protected_keys", {}).get(provider, [])
    if isinstance(raw_protected, list):
        protected_patterns.extend([p.strip() for p in raw_protected if isinstance(p, str) and p.strip()])

    busy_patterns = []
    provider_leases = lease.get("leases", {}).get(provider, {})
    if isinstance(provider_leases, dict):
        for entry in provider_leases.values():
            if not isinstance(entry, dict):
                continue
            status = str(entry.get("status", "")).strip().lower()
            if status == "protected":
                protected_patterns.extend(_extract_patterns(entry))
            elif status == "busy":
                if _is_lease_busy_active(entry, lease_updated_at, max_hours=max_hours):
                    busy_patterns.extend(_extract_patterns(entry))

    if not busy_patterns:
        return keys

    filtered = [
        k for k in keys
        if _matches_any(k, protected_patterns) or not _matches_any(k, busy_patterns)
    ]
    return filtered if filtered else keys

def load_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except json.JSONDecodeError:
                return {}
    return {}

def save_config(config, sync_backup=True):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)
    if sync_backup:
        try:
            from backup_manager import sync_to_backup
            sync_to_backup()
        except Exception:
            pass


def parse_keys_list(raw_keys) -> list:
    if not raw_keys:
        return []
    if isinstance(raw_keys, list):
        return [k.strip() for k in raw_keys if k and k.strip()]
    # 支援逗號、分號、換行分隔
    delims = [',', ';', '\n', '\r']
    text = str(raw_keys)
    for d in delims:
        text = text.replace(d, ' ')
    return [k.strip() for k in text.split() if k.strip()]

def get_all_groq_keys(respect_lease: bool = True) -> list:
    config = load_config()
    raw = config.get("GROQ_API_KEY", "")
    keys = parse_keys_list(raw)
    if keys:
        return _filter_keys_by_lease(keys, "groq") if respect_lease else keys
    env_key = os.environ.get("GROQ_API_KEY", "")
    if env_key:
        keys = parse_keys_list(env_key)
        if keys:
            set_api_key(env_key)
            return _filter_keys_by_lease(keys, "groq") if respect_lease else keys
    return []

def get_current_groq_key() -> str:
    global _current_key_idx
    keys = get_all_groq_keys()
    if not keys:
        return ""
    if _current_key_idx >= len(keys):
        _current_key_idx = 0
    return keys[_current_key_idx]

def rotate_groq_key() -> str:
    global _current_key_idx
    keys = get_all_groq_keys()
    if len(keys) <= 1:
        return ""
    _current_key_idx = (_current_key_idx + 1) % len(keys)
    print(f"🔄 已輪替至第 {_current_key_idx + 1}/{len(keys)} 組 Groq API Key")
    return keys[_current_key_idx]

def get_next_groq_key() -> str:
    """SOP-046: 每次請求交替推進 Groq Key (Round-Robin 負載平衡)"""
    global _current_key_idx
    keys = get_all_groq_keys()
    if not keys:
        return ""
    if len(keys) == 1:
        _current_key_idx = 0
        return keys[0]
    if _current_key_idx >= len(keys):
        _current_key_idx = 0
    key = keys[_current_key_idx]
    _current_key_idx = (_current_key_idx + 1) % len(keys)
    return key

def get_api_key() -> str:
    keys = get_all_groq_keys(respect_lease=False)
    if keys:
        return ", ".join(keys)
    return ""

def set_api_key(api_key):
    config = load_config()
    config["GROQ_API_KEY"] = api_key
    save_config(config)

_current_gemini_key_idx = 0

def get_all_gemini_keys(respect_lease: bool = True) -> list:
    config = load_config()
    raw = config.get("GEMINI_API_KEY", "")
    keys = parse_keys_list(raw)
    if keys:
        return _filter_keys_by_lease(keys, "gemini") if respect_lease else keys
    env_key = os.environ.get("GEMINI_API_KEY", "")
    if env_key:
        keys = parse_keys_list(env_key)
        if keys:
            return _filter_keys_by_lease(keys, "gemini") if respect_lease else keys
    return []

def get_current_gemini_key() -> str:
    global _current_gemini_key_idx
    keys = get_all_gemini_keys()
    if not keys:
        return ""
    if _current_gemini_key_idx >= len(keys):
        _current_gemini_key_idx = 0
    return keys[_current_gemini_key_idx]

def rotate_gemini_key() -> str:
    global _current_gemini_key_idx
    keys = get_all_gemini_keys()
    if len(keys) <= 1:
        return ""
    _current_gemini_key_idx = (_current_gemini_key_idx + 1) % len(keys)
    print(f"🔄 已輪替至第 {_current_gemini_key_idx + 1}/{len(keys)} 組 Gemini API Key")
    return keys[_current_gemini_key_idx]

def get_next_gemini_key() -> str:
    """SOP-046: 每次請求交替推進 Gemini Key (Round-Robin 負載平衡)"""
    global _current_gemini_key_idx
    keys = get_all_gemini_keys()
    if not keys:
        return ""
    if len(keys) == 1:
        _current_gemini_key_idx = 0
        return keys[0]
    if _current_gemini_key_idx >= len(keys):
        _current_gemini_key_idx = 0
    key = keys[_current_gemini_key_idx]
    _current_gemini_key_idx = (_current_gemini_key_idx + 1) % len(keys)
    return key

def get_gemini_api_key() -> str:
    return get_current_gemini_key()

def get_gemini_api_key_display() -> str:
    keys = get_all_gemini_keys(respect_lease=False)
    if keys:
        return ", ".join(keys)
    return ""

def set_gemini_api_key(api_key):
    config = load_config()
    config["GEMINI_API_KEY"] = api_key
    save_config(config)

import datetime

def get_student_reminder_status() -> dict:
    config = load_config()
    reminder = config.get("STUDENT_REMINDER", {})
    if not isinstance(reminder, dict):
        reminder = {}
    return {
        "last_reminded_year": reminder.get("last_reminded_year", 0),
        "snoozed_until": reminder.get("snoozed_until", "")
    }

def set_student_reminder_done(year: int = None):
    if year is None:
        year = datetime.date.today().year
    config = load_config()
    reminder = config.get("STUDENT_REMINDER", {})
    if not isinstance(reminder, dict):
        reminder = {}
    reminder["last_reminded_year"] = int(year)
    reminder["snoozed_until"] = ""
    config["STUDENT_REMINDER"] = reminder
    save_config(config)

def set_student_reminder_snooze(days: int = 7):
    snooze_date = datetime.date.today() + datetime.timedelta(days=days)
    config = load_config()
    reminder = config.get("STUDENT_REMINDER", {})
    if not isinstance(reminder, dict):
        reminder = {}
    reminder["snoozed_until"] = snooze_date.isoformat()
    config["STUDENT_REMINDER"] = reminder
    save_config(config)

def should_prompt_student_reminder(force_check_month: int = None) -> bool:
    today = datetime.date.today()
    month = today.month if force_check_month is None else force_check_month
    # 每年 6 月 (學期末/新學年度交接期)
    if month != 6:
        return False
    
    status = get_student_reminder_status()
    # 如果今年已經確認過，不再提醒
    if status["last_reminded_year"] >= today.year:
        return False
        
    # 如果設定了稍後提醒 (Snooze)，檢查是否尚未到期
    snooze_str = status.get("snoozed_until", "")
    if snooze_str:
        try:
            snooze_date = datetime.date.fromisoformat(snooze_str)
            if today < snooze_date:
                return False
        except Exception:
            pass
            
    return True
    

def get_window_geometry(win_name: str) -> str:
    """取得指定視窗上次儲存的幾何尺寸與位置 (如 '1120x680+150+80')"""
    config = load_config()
    geoms = config.get("WINDOW_GEOMETRY", {})
    if isinstance(geoms, dict):
        return str(geoms.get(win_name, "")).strip()
    return ""

def set_window_geometry(win_name: str, geometry_str: str):
    """儲存指定視窗的幾何尺寸與位置 (不觸發 Dropbox 備份同步，零磁碟與網路負擔)"""
    if not geometry_str or not isinstance(geometry_str, str):
        return
    config = load_config()
    geoms = config.get("WINDOW_GEOMETRY", {})
    if not isinstance(geoms, dict):
        geoms = {}
    geoms[win_name] = geometry_str.strip()
    config["WINDOW_GEOMETRY"] = geoms
    save_config(config, sync_backup=False)


_dedicated_gemini_idx = 0

def get_all_dedicated_gemini_audio_keys() -> list:
    """取得 NoType 極短孤島語音專用的獨立 Gemini API Key 清單（與翻譯池物理隔離）"""
    config = load_config()
    raw = config.get("DEDICATED_GEMINI_AUDIO_KEY", "")
    return parse_keys_list(raw)

def get_next_dedicated_gemini_audio_key() -> str:
    """SOP-046: 每次短詞語音直聽交替推進專屬池中下一支 Gemini Key (Round-Robin 負載平衡)"""
    global _dedicated_gemini_idx
    keys = get_all_dedicated_gemini_audio_keys()
    if not keys:
        return ""
    if _dedicated_gemini_idx >= len(keys):
        _dedicated_gemini_idx = 0
    key = keys[_dedicated_gemini_idx]
    _dedicated_gemini_idx = (_dedicated_gemini_idx + 1) % len(keys)
    return key

def get_dedicated_gemini_audio_key() -> str:
    """相容介面：回傳下一支專屬 Gemini 短詞音訊 Key"""
    return get_next_dedicated_gemini_audio_key()

