# 🌲 NoType 歷史版本樹 (Project Version Tree)

> **核心定位**：本文件與專案說明書 (`README.md` / `ANTIGRAVITY.md`) 具同等級核心地位。  
> 📌 **當前身處分支**：`main` (HEAD -> `2530fce`)  
> 🚦 **工作區狀態**：✅ 工作目錄整潔 (Clean)  
> 🕒 **最後更新時間**：`2026-12-06 14:24:58`

---

### 1. 視覺化分支分岔樹 (Visual Branch Graph)
*註：垂直由上往下演進，主線以 1, 2, 3 編號，分岔以 1-1, 1-2, 1-1-1 階層式編號，清晰大字不擠壓。*

```mermaid
flowchart TD
    %% 雙壁版本樹專用視覺化配色風格 (由上而下 TD 垂直大字純中文版)
    classDef default fill:#f8f9fa,stroke:#495057,stroke-width:1.8px,color:#212529,font-size:13px;
    classDef current fill:#ffebee,stroke:#c00000,stroke-width:3px,color:#900,font-weight:bold,font-size:13px;
    classDef mergeNode fill:#e3f2fd,stroke:#1565c0,stroke-width:2px,color:#0d47a1,font-size:13px;
    classDef detour fill:#fff3e0,stroke:#e65100,stroke-width:2px,color:#b78103,font-size:13px;
    classDef transplant fill:#f3e5f5,stroke:#4a148c,stroke-width:2.5px,color:#4a148c,font-weight:bold,font-size:13px;
    n_7c78950(["1. 【文件】sync VERSION_TRE.."]):::default
    n_62fd4fa(["2. 【修復】balance Whisper .."]):::default
    n_6471493(["3. 【修復】slim Whisper/LLM.."]):::default
    n_55744f8(["4. 【功能】add 3-min short-.."]):::default
    n_dcfc607(["5. 【功能】expand Account H.."]):::default
    n_6b95cbd(["6. 【修復】remove Gemini sh.."]):::default
    n_b3fc607(["7. 【維護】add 世華, 國泰世華, 市華.."]):::default
    n_d85c923(["8. 【功能】add Soft AGC aud.."]):::default
    n_4432400(["9. 【功能】adopt VoiceType2.."]):::default
    n_07c0fef(["10. 【維護】還原 LLM temperatu.."]):::default
    n_6954e6b(["11. 【功能】expand to 7-Groq.."]):::default
    n_2530fce(["12. 【功能】實裝跨專案 API 金鑰租約自動.."]):::current
    n_7c78950 --> n_62fd4fa
    n_62fd4fa --> n_6471493
    n_6471493 --> n_55744f8
    n_55744f8 --> n_dcfc607
    n_dcfc607 --> n_6b95cbd
    n_6b95cbd --> n_b3fc607
    n_b3fc607 --> n_d85c923
    n_d85c923 --> n_4432400
    n_4432400 --> n_07c0fef
    n_07c0fef --> n_6954e6b
    n_6954e6b --> n_2530fce
```

---

### 2. 時光機回溯與存檔對照表 (Time Machine & Commit Log)
*註：點選或複製時光機指令，可隨時一鍵跳轉回任一歷史版本。*

| 編號 (No.) | 存檔ID (Hash) | 提交時間 | 分支/標籤 | 說明 (Commit Message) | 時光機指令 (前往此版本) |
| :---: | :---: | :---: | :---: | :--- | :--- |
| **12** | `2530fce` | 2026-12-06 14:24 |  `HEAD -> main` | 【功能】實裝跨專案 API 金鑰租約自動禮讓機制（讀取 api_lease.json 避開 busy 金鑰並永久保護互動保底專線） | `git checkout 2530fce` |
| **11** | `6954e6b` | 2026-12-06 14:04 |  `origin/main, origin/HEAD` | 【功能】expand to 7-Groq + 8-Gemini cross-account pool, widen STT timeout to 6s & fix offline app_mode bug 任務 79 | `git checkout 6954e6b` |
| **10** | `07c0fef` | 2026-12-03 00:02 |  | 【維護】還原 LLM temperature back to 黃金版-era 0.1 | `git checkout 07c0fef` |
| **9** | `4432400` | 2026-12-02 03:17 |  | 【功能】adopt VoiceType2 natural Whisper prompt, long-text smart paragraphing & window-標題 自動 memory reset 任務 78 | `git checkout 4432400` |
| **8** | `d85c923` | 2026-12-02 01:51 |  | 【功能】add Soft AGC audio normalization & tune LLM temperature to 0.2 任務 77 | `git checkout d85c923` |
| **7** | `b3fc607` | 2026-12-02 01:37 |  | 【維護】add 世華, 國泰世華, 市華->世華 & 比進去->補進去 to lexicon | `git checkout b3fc607` |
| **6** | `6b95cbd` | 2026-12-02 00:41 |  | 【修復】remove Gemini short-audio 429 stall, add >=6 char memory guard, fix 待研究 & return H1/H2 任務 76 | `git checkout 6b95cbd` |
| **5** | `dcfc607` | 2026-12-01 01:43 |  | 【功能】expand Account H dedicated Gemini short-audio pool to 8-key round-robin 4,000 RPD | `git checkout dcfc607` |
| **4** | `55744f8` | 2026-12-01 01:39 |  | 【功能】add 3-min short-term dictation memory & dedicated Gemini 3.5 Flash-Lite short-audio fast-track 任務 75 | `git checkout 55744f8` |
| **3** | `6471493` | 2026-11-30 13:05 |  | 【修復】slim Whisper/LLM prompts by 65% 搭配 動態 dict injection & contextual 校期->效期 任務 74 | `git checkout 6471493` |
| **2** | `62fd4fa` | 2026-11-27 23:51 |  | 【修復】balance Whisper prompt dimensions 與 uncap full dictionary 針對 LLM homophone self-healing | `git checkout 62fd4fa` |
| **1** | `7c78950` | 2026-11-27 11:29 |  | 【文件】sync VERSION_TREE 針對 任務 72 | `git checkout 7c78950` |
| **-** | `785a7bb` | 2026-11-27 11:29 |  | 【修復】upgrade Gemini fallback to gemini-3.5-flash 與 implement silent failover 任務 72 | `git checkout 785a7bb` |
| **-** | `0264f25` | 2026-11-26 11:57 |  | 【同步】同步日常學習詞彙本機與版本樹更新 任務 71 雙擎交錯實裝 | `git checkout 0264f25` |
| **-** | `7475ca1` | 2026-11-24 16:35 |  | 【文件】更新版本樹 任務 70 孤島短語三階防護實裝 HEAD -> e918eec | `git checkout 7475ca1` |
| **-** | `e918eec` | 2026-11-24 16:35 |  | 【修復】實裝孤島短語如截圖一三階加固防護 Prompt先驗+LLM案例+物理秒殺兜底 任務 70 | `git checkout e918eec` |
| **-** | `af77786` | 2026-11-23 19:34 |  | 【文件】收工封裝完成 VERSION_TREE HEAD -> 2516eea | `git checkout af77786` |
| **-** | `2516eea` | 2026-11-23 19:33 |  | 【文件】最終收工同步 VERSION_TREE.md HEAD -> a3811e6 | `git checkout 2516eea` |
| **-** | `a3811e6` | 2026-11-23 19:27 |  | 【文件】同步版本樹至最新狀態 24 支 Gemini API 金鑰三軌負載平衡 | `git checkout a3811e6` |
| **-** | `297e9ec` | 2026-11-23 19:20 |  | 【文件】收工同步版本樹與全局超大腦地圖 任務 68 圓滿收工 | `git checkout 297e9ec` |
| **-** | `dc9d613` | 2026-11-23 19:12 |  | 【文件】更新版本樹 更好➔根號 誤殺修正 | `git checkout dc9d613` |
| **-** | `209af02` | 2026-11-23 19:12 |  | 【修復】剔除 corrections.json 倒置之 更好➔根號 映射，並強化 ambient 語境長度防護 任務 68 | `git checkout 209af02` |
| **-** | `bc83599` | 2026-11-23 16:45 |  | 【文件】收工同步版本樹與全局超大腦地圖 | `git checkout bc83599` |
| **-** | `c38586c` | 2026-11-23 16:07 |  | 【文件】同步收工版本樹 VERSION_TREE SOP-046 多金鑰交替平衡上線 | `git checkout c38586c` |
| **-** | `7373595` | 2026-11-23 16:07 |  | 【功能】實作 SOP-046 多金鑰跨帳號 1:1 交錯輪替負載平衡與旗艦模型優先保護機制 | `git checkout 7373595` |

---

### 3. 現存分支架構 (Active Branches)
- 🌿 `main` **(HEAD 當前所在)**

---

### 4. 終端完整拓撲圖 (Terminal ASCII Graph)
```text
* 2530fce (HEAD -> main) 【功能】實裝跨專案 API 金鑰租約自動禮讓機制（讀取 api_lease.json 避開 busy 金鑰並永久保護互動保底專線）
* 6954e6b (origin/main, origin/HEAD) feat: expand to 7-Groq + 8-Gemini cross-account pool, widen STT timeout to 6s & fix offline app_mode bug (Task 79)
* 07c0fef chore: restore LLM temperature back to golden-era 0.1
* 4432400 feat: adopt VoiceType2 natural Whisper prompt, long-text smart paragraphing & window-title auto memory reset (Task 78)
* d85c923 feat: add Soft AGC audio normalization & tune LLM temperature to 0.2 (Task 77)
* b3fc607 chore: add 世華, 國泰世華, 市華->世華 & 比進去->補進去 to lexicon
* 6b95cbd fix: remove Gemini short-audio 429 stall, add >=6 char memory guard, fix 待研究 & return H1/H2 (Task 76)
* dcfc607 feat: expand Account H dedicated Gemini short-audio pool to 8-key round-robin (4,000 RPD)
* 55744f8 feat: add 3-min short-term dictation memory & dedicated Gemini 3.5 Flash-Lite short-audio fast-track (Task 75)
* 6471493 fix: slim Whisper/LLM prompts by 65% with dynamic dict injection & contextual 校期->效期 (Task 74)
* 62fd4fa fix: balance Whisper prompt dimensions and uncap full dictionary for LLM homophone self-healing
* 7c78950 docs: sync VERSION_TREE for Task 72
* 785a7bb fix: upgrade Gemini fallback to gemini-3.5-flash and implement silent failover (Task 72)
* 0264f25 【同步】同步日常學習詞彙本機與版本樹更新 (任務 71 雙擎交錯實裝)
* 7475ca1 【文件】更新版本樹 任務 70 孤島短語三階防護實裝 (HEAD -> e918eec)
* e918eec 【修復】實裝孤島短語如截圖一三階加固防護 (Prompt先驗+LLM案例+物理秒殺兜底) 任務 70
* af77786 【文件】收工封裝完成 VERSION_TREE (HEAD -> 2516eea)
* 2516eea 【文件】最終收工同步 VERSION_TREE.md (HEAD -> a3811e6)
* a3811e6 【文件】同步版本樹至最新狀態 (24 支 Gemini API 金鑰三軌負載平衡)
* 297e9ec docs: 收工同步版本樹與全局超大腦地圖 (Task 68 圓滿收工)
* dc9d613 docs: 更新版本樹 (更好➔根號 誤殺修正)
* 209af02 fix: 剔除 corrections.json 倒置之 更好➔根號 映射，並強化 ambient 語境長度防護 (Task 68)
* bc83599 docs: 收工同步版本樹與全局超大腦地圖
* c38586c docs: 同步收工版本樹 VERSION_TREE (SOP-046 多金鑰交替平衡上線)
* 7373595 feat: 實作 SOP-046 多金鑰跨帳號 1:1 交錯輪替負載平衡與旗艦模型優先保護機制
```

---
*💡 由全域工具 `git_version_tree.py` 自動生成與維護，每次收工自動同步更新。*
