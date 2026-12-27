---
name: industrial-setup
description: Teach the Industrial AI Kit a new product from photos of good parts, so it can find defects later. Use when the user wants to set up, train, learn or re-learn a product or part for visual quality inspection.
license: MIT
compatibility: Needs the industrial-kit command (Python package industrial-ai-kit)
---

# Set up a product

1. Get two things: a short product name (letters, digits, `-`, `_`) and a folder with photos of **good** parts only. Do not open the photos yourself; the command reads them.
2. Run `industrial-kit products --json` to see whether the name is taken. If it is, ask before learning it again: `--replace` drops the old version.
3. Run:

   `industrial-kit setup NAME GOOD_FOLDER --json`

   Add `--fast` only if the user wants speed over accuracy or has a slow computer. It can take a few minutes.
4. Tell the user the number of photos used and every entry in `warnings`.
   - `suspect_photos`: ask the user to look at these. If one shows a defect, they move it out and you run setup again with `--replace`. Never move or delete photos yourself.
   - Fewer than 20 photos: say the limit is a rough estimate.
5. If the user has photos with known answers, offer `industrial-kit evaluate NAME GOOD BAD --json` and report defects found and false alarms.

If the command is missing, try `.venv/bin/industrial-kit`. If that fails too, tell the user to install the kit; do not write a replacement.
