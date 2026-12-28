# Industrial AI Kit

[![tests](https://github.com/AliHaider5577/industrial-ai-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/AliHaider5577/industrial-ai-kit/actions/workflows/ci.yml)

*The first kit of [AI Kits by Ali](https://learnaiwithali.com/ai-kits/): AI toolkits that publish their accuracy and cost.*

**Full write-up:** [learnaiwithali.com/projects/industrial-ai-kit](https://learnaiwithali.com/projects/industrial-ai-kit/)

Check product photos for defects, on your own computer. The kit learns a product from photos of **good** parts only, then marks new photos as pass or fail and shows where the problem is.

Code makes every pass/fail decision, so an inspection uses **zero AI tokens** and needs no API key.

![Three circuit boards that failed: bent pins, a missing sensor cover and a solder bridge. Each row shows a good board, the checked board with a red box, and a zoom.](https://raw.githubusercontent.com/AliHaider5577/industrial-ai-kit/main/docs/example.jpg)

*Real output. Left to right: a good part, the checked part, a zoom. Photos: [VisA](https://github.com/amazon-science/spot-diff), CC BY 4.0, resized and marked.*

## Does it work?

Measured on VisA, a public set of 12 products, with default settings. Eight of the products were never used to choose those settings:

| 8 products, fair test | Result |
| --- | --- |
| Defects found | 77.5% |
| Defects found or marked "borderline" for a person | 85.8% |
| Good parts stopped by mistake | 5.7% (the setting asks for 5%) |
| AI tokens used | 0 |

It is strong on some products (99% of defects found on pipe fryum, 98% on one circuit board) and weak on others (38% on macaroni2, several small pieces in one photo). **Test it on your own parts before you trust it.** All numbers, also the bad ones: [docs/RESULTS.md](https://github.com/AliHaider5577/industrial-ai-kit/blob/main/docs/RESULTS.md).

> Status: early version (0.5).

## Install

Needs Python 3.10 or newer.

```bash
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install industrial-ai-kit
```

The first setup downloads a vision model once (about 275 MB, or 47 MB with `--fast`).

## Use

```bash
# 1. Learn a product from a folder of good photos (20 or more is best)
industrial-kit setup bracket photos/good

# 2. Check new photos and write a report
industrial-kit inspect bracket photos/today --out inspection-today

# 3. Measure accuracy on photos where you know the answer
industrial-kit evaluate bracket photos/test-good photos/test-bad
```

`inspection-today` then holds `report.html` for people, `results.csv` for spreadsheets and `results.json` for programs.

| Option | What it does |
| --- | --- |
| `--json` | Short output for scripts and AI assistants: totals, the worst fails, and every photo a person should check |
| `--strict` | Exit code 1 if any photo fails or cannot be read |
| `--fast` | Smaller vision model, for `setup` |
| `--false-alarms 5` | For `setup`: how many percent of good parts may be stopped by mistake. Lower means more missed defects |
| `--replace` | Learn an existing product again, for `setup` |
| `--home` | Where products are stored (default `.industrial-kit`) |

## Use it with an AI assistant

The kit comes with four skills, so Claude Code, Codex and other tools that read `SKILL.md` can run it for you. Add them to the project where your photos are:

```bash
industrial-kit skills                        # all four, for Claude Code and Codex
industrial-kit skills --for claude --only inspect explain   # only what you need
```

Then restart the assistant and ask in plain words, for example "check the photos in photos/today for the bracket".

| Skill | What it does | What the AI reads |
| --- | --- | --- |
| `industrial-setup` | Learns a product | Short text |
| `industrial-inspect` | Checks photos | Short text, never the photos |
| `industrial-explain` | Describes a defect and finds the likely cause in **your** manuals | One small picture per part (1164 x 384), plus up to two passages |
| `industrial-report` | Writes a batch report | Totals and patterns only |

The AI cannot change a verdict. Causes come from your manuals and are suggestions for a person to confirm. PDF manuals need `pip install "industrial-ai-kit[pdf]"`.

To inspect and explain in one step, so the assistant needs fewer calls and fewer tokens:

```bash
industrial-kit inspect bracket photos/today --explain 1 --manuals docs/ --json
```

The same steps work without AI: `industrial-kit evidence`, `manual` and `summary`.

## Use it with an API key

No AI assistant needed. Make a file named `.env` in the folder you work in and put one key in it, for example `GEMINI_API_KEY=your-key` ([all names](https://github.com/AliHaider5577/industrial-ai-kit/blob/main/.env.example)). Never share that file. Then:

```bash
industrial-kit explain bracket inspection-today --provider gemini --manuals docs/
```

It shows the highest possible cost and asks before it sends anything.

| `--provider` | Key in `.env` | Default model |
| --- | --- | --- |
| `gemini` | `GEMINI_API_KEY` (has a free tier) | `gemini-3.1-flash-lite` |
| `openai` | `OPENAI_API_KEY` | `gpt-6-luna` |
| `claude` | `ANTHROPIC_API_KEY` | `claude-haiku-5-5` |
| `local` | none | choose with `--model` (Ollama or another OpenAI-compatible server) |

- Only Gemini has been tested live so far. The other three were tested against a stand-in server: please [report](https://github.com/AliHaider5577/industrial-ai-kit/issues) what you find.
- `--estimate` shows the cost and sends nothing. `--max-tokens` is a hard limit for the run (default 20,000).
- `--parts` sets how many of the worst photos to explain (default 3). Photos that passed are never sent.
- The same question is never paid for twice: answers are kept in a local cache.
- `industrial-kit usage` shows the real tokens used and their cost.
- The AI only describes the picture and picks a section number, plus a second one if it is in doubt. The kit copies those sections from your manual word for word, so the AI cannot make up a cause.

**What leaves your computer:** one small picture per failed part, the product name and short manual extracts, sent to the provider you choose. Check the provider's data terms before you send confidential parts. On Gemini's free tier, Google may use your data to improve its products. With `local` pointed at your own computer, nothing leaves it.

Prices in the code were checked on 27 December 2026 and can change.

## Good to know

- An unreadable photo is reported as an error, never as a pass.
- Photos close to the limit are marked **borderline**, so a person can look.
- Setup warns about "good" photos that look unusual and leaves them out when it sets the limit. Check them: a hidden defect there makes the kit miss real ones.
- Photos already checked are answered from a cache.
- The good photos must show every normal position. If parts can lie rotated, include rotated good parts, or the kit will call the whole part unusual.
- Use the same camera, light and framing for good photos and new ones. The kit finds what looks *different*, whatever the reason.
- This is a tool to support inspection. Do not use it as the only check on safety-critical parts.

## How it works

The method is [PatchCore](https://arxiv.org/abs/2106.08265) (Roth et al., CVPR 2022), written in plain PyTorch. Each photo is cut into patches, and each patch is compared with patches from good parts. The pass/fail limit is set from good photos that the model had not seen.

`src/kitcore` holds the small core that future kits will share. `src/industrial_kit` holds the inspection kit.

## Develop

```bash
git clone https://github.com/AliHaider5577/industrial-ai-kit.git
cd industrial-ai-kit
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
ruff check . && pytest
```

## Author

Built by [Ali Haider](https://learnaiwithali.com), with AI assistance.

## Licence

The code is MIT. The vision model weights come from torchvision and were trained on ImageNet, so check their terms before commercial use.
