# STW 2D Studio

AI-powered **2D Animation Automation & Multi-App Publisher** combining:
- **STW Cut UI & Operations** (`stw-cut-deploy.zip`): Dark-sidebar / light-workspace web dashboard, live IST clock, Connected Apps OAuth (YouTube, Instagram, TikTok) + Custom Webhooks (n8n, Make, Zapier), AI Provider BYOK settings + token usage tracking, and IST **Post Queue & Rescheduler**.
- **BitsLogic AI Automation Logic** (`BitsLogicReelAutomation-main.zip`): Autonomous multi-stage workflow (`research` → `hooks` → `strategy` → `script` ↔ `factcheck` → `style` → `2D scenes` → `2D MP4 render` → `framecheck` → `cover` → `approval` → `publish`), editable agent prompts, Hook Bank, Content Map, Lessons Learned, and Telegram Approve/Edit bot support.

## Quick Start

```bash
pip install -r requirements.txt
python main.py
```

Open `http://127.0.0.1:8765` in your browser.
- Add your AI key in **Settings → AI Provider** (or test immediately using **Demo mode**).
- Connect YouTube, Instagram, TikTok, Telegram, Discord, or Custom Webhooks in **Settings → Connected Apps**.
- Create an **Automation Workspace**, click **Run Full Pipeline**, review the rendered 2D animation MP4 & contact sheet, approve it, and **Reschedule** uploads anytime in IST from the Home **Post Queue**.

## Tests

```bash
python tests/test_app.py
```
