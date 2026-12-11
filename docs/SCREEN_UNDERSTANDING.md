# How Kartam knows what is on the screen

Research notes, 2026-12-10. The question: how can a voice assistant find and click *anything*
a mouse user could, in any app?

## The four ways an AI can "see" a screen

| Source | What it gives | Strengths | Weak spots |
|---|---|---|---|
| **Accessibility tree** (Windows UI Automation, what NVDA/Narrator read) | Every control's name, role, state and exact rectangle | Exact, fast (tens of ms with a cache request), free, no model; covers Chrome/Edge web pages, Office, Explorer, Settings, most apps; confirms an action worked | Custom-drawn UIs (games, canvas apps, some Electron/Java apps, images, remote desktops) expose little or nothing |
| **OCR** (Windows built-in OCR, on the laptop) | Every word on screen and its box | Covers text the tree lacks; runs offline in ~100 ms; no server | Only text: no icons, no "the gear button"; doc says unpackaged apps may need package identity (to verify) |
| **Screen parser** (OmniParser v2 style: detector + captioner) | Boxes for icons and controls, with short descriptions | Fills the tree's gaps; Microsoft's UFO2 turns these into "pseudo-UIA" controls | Needs a GPU-served detector model |
| **Grounding model** ("where is X?" → x, y), e.g. UI-TARS-1.5, GTA1, UGround, GUI-Eyes | Coordinates of a described target | Works on anything visible | General VLMs are bad at it; needs a model trained for GUIs; slower |

## What the research says

- The best Windows agent design (Microsoft UFO2) is **hybrid**: UI Automation first, a vision
  parser (OmniParser v2) only for what UIA misses, and vision detections merged into the same
  control list the planner reads. Kartam's v2 plan already follows this order.
- General multimodal models gain a lot from the accessibility tree; models trained on GUIs can
  work from screenshots alone. Patram is a general document model, not GUI-trained.
- The tree also gives a free success check after each action ("is the dialog gone?"); a
  screenshot has to be re-interpreted every time.
- The **numbered list** ("Set-of-Mark") is the standard way to let a language model click:
  number the elements, the model answers with a number, the laptop clicks that element's
  exact rectangle. The model never guesses pixels.
- Grounding benchmarks (ScreenSpot-Pro, high-resolution professional apps): older 7B models
  ~19%, current GUI-trained 7B models ~50-60%. Small GUI models (2-3B) do well on ordinary
  apps. Untrained VLMs are far lower.

## What we measured on Mancha (this laptop, 1920x1080)

- **Patram1.5-7B as a pointer: not usable.** Asked for the Windows Start button on a real
  screenshot, it answered `x: 0` (wrong) and took 30-60 s at 512-768 px. On a small synthetic
  image this morning it located a button in 0.4-0.7 s, so it can read, but it is not trained
  to point on real screens.
- **Kimi-VL-A3B-Thinking:** errors/unparsable on the same test.
- Mancha latency was very uneven today (a 5-token chat reply took 36 s at one point).

### Retest, 2026-12-11: Patram can point

The models answer on a **0-1000 scale**, not in pixels. Read that way:

- **Real File Explorer window** (1918x1018, captured with PrintWindow so nothing else on screen
  was sent), 5 targets checked against UI Automation boxes: two files, a folder, and two
  icon-only buttons (Delete, Refresh). Patram1.5-7B 5/5 in 1.2-2.2 s; Qwen3.8-27B 5/5 in ~2.4 s;
  gemma-4-31b 3/5 (missed both icons). Times are with 15 requests in flight.
- **Drawn 1920x1080 screen**, 4 targets including an unlabeled gear icon: all three 4/4.
- So yesterday's "x = 0" was most likely its answer read as pixels, on a slow Mancha day.
- Not yet tested: dense screens (browser pages, Office ribbon), high DPI, several monitors.
- The same Explorer window lists every file in the accessibility tree, so "open this CLAUDE.md
  file" there needs no vision at all: the planner picks the file's number.

## What Kartam does now (branch v2/laptop-core)

1. After every action the laptop lists everything clickable in the window (UIA cache
   request, one cross-process call, max 80 items) and sends it numbered with the window title.
2. The planner clicks by number. Profile pickers, sign-in and cookie popups, dialogs, links,
   menus, list items: anything in the tree.
3. A click uses the control's own Invoke action when the element under that point is the
   one listed, else a real mouse click at its centre.
4. Clicks by number pass the same safety checks (a numbered "Pay now" still needs a yes).
5. Kill switch: Ctrl+Shift+X, the Stop button, or saying "stop".

## Recommended next steps, in order

1. **OCR words as extra elements (laptop, no model).** When the tree list is thin, add OCR
   words/lines with boxes to the same numbered list. Covers images of text, canvas apps,
   PDFs-as-images, remote desktops. Offline and cheap.
2. **Screen-change awareness.** Re-list when the foreground window or its title changes; tell
   the user out loud when a dialog or popup appears ("A sign-in window opened").
3. **"What's on my screen?"** Read the numbered list and the summary aloud;
   let the user say "click 4" or "next / previous" to move through elements like a screen
   reader, with the planner optional.
4. **Pointing with Patram** (on Mancha now; see the retest above) for icons without names and
   fully custom UIs: answer in 0-1000 coordinates, convert to window pixels, click, verify.
   Try Patram as a screen parser too. Any model Mancha serves may be used (decided
   2026-12-11), so if Patram falls short on the task suite, ask Mancha to serve OmniParser v2
   (parser) or UI-TARS-1.5-7B / UGround-V1-7B (pointing).
5. **Browser extras:** for Chrome/Edge, read the page URL from the address-bar element so the
   planner knows where it is.

## Sources

- [UFO2: The Desktop AgentOS (Microsoft Research)](https://arxiv.org/abs/2504.14603), [docs](https://microsoft.github.io/UFO/ufo2/overview)
- [GUI Grounding for Computer-Use Agents: A Survey](https://www.preprints.org/manuscript/202611.0431)
- [UGround: Navigating the Digital World as Humans Do](https://arxiv.org/pdf/2410.05243)
- [ScreenSpot-Pro benchmark](https://arxiv.org/html/2504.07981v1)
- [MVP: Multiple View Prediction Improves GUI Grounding (CVPR 2026)](https://openaccess.thecvf.com/content/CVPR2026/papers/Zhang_MVP_Multiple_View_Prediction_Improves_GUI_Grounding_CVPR_2026_paper.pdf)
- [GUI-Eyes](https://arxiv.org/pdf/2601.09770)
- [OmniBench: virtual agent capabilities](https://arxiv.org/pdf/2506.08933)
- [Stop Guessing Pixels: accessibility-first grounding](http://jocheojeda.com/2026/08/22/at-spi-first-grounding/)
- [Windows.Media.Ocr](https://learn.microsoft.com/uwp/api/windows.media.ocr), [OcrWord.BoundingRect](https://learn.microsoft.com/uwp/api/windows.media.ocr.ocrword.boundingrect?view=winrt-22621)
