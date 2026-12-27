# Results

Version 0.5.0, 27 December 2026, on a MacBook Air M1 with 8 GB memory. Default settings, no AI involved in any pass or fail.

## Finding defects: VisA

[VisA](https://github.com/amazon-science/spot-diff) has 12 products. The kit learned each one from 300 good photos of the official training split and was tested on the official test photos: 100 with defects and 50 to 101 good ones per product.

| Product | AUROC | Defects found | Found or borderline | False alarms |
| --- | --- | --- | --- | --- |
| capsules | 0.848 | 55% | 77% | 6.7% |
| chewinggum | 0.990 | 96% | 99% | 4.0% |
| fryum | 0.973 | 81% | 88% | 4.0% |
| macaroni2 | 0.780 | 38% | 53% | 5.0% |
| pcb2 | 0.927 | 83% | 89% | 8.0% |
| pcb3 | 0.929 | 70% | 81% | 5.0% |
| pcb4 | 0.993 | 98% | 99% | 5.0% |
| pipe_fryum | 0.998 | 99% | 100% | 8.0% |
| **Average, fair test (8)** | **0.930** | **77.5%** | **85.8%** | **5.7%** |
| candle | 0.953 | 71% | 79% | 4.0% |
| cashew | 0.969 | 77% | 87% | 2.0% |
| macaroni1 | 0.907 | 40% | 50% | 4.0% |
| pcb1 | 0.955 | 92% | 98% | 10.0% |
| Average, used for tuning (4) | 0.946 | 70.0% | 78.5% | 5.0% |

- **AUROC** says how well defects are ranked above good parts: 1.0 is perfect, 0.5 is guessing.
- **Borderline** photos are within 5% of the limit. The kit lists them for a person to check.
- Setup took about 2.7 minutes per product, and checking a photo about 0.12 seconds.

### Why two averages?

Version 0.4 set the pass/fail limit much too high. It ranked defects fairly well but caught few of them. The new limit rule and the larger image size were chosen by looking at four products only. The other eight had been measured with version 0.4, but played no part in those choices.

| Average | Version | AUROC | Defects found | False alarms |
| --- | --- | --- | --- | --- |
| Fair test (8) | 0.4 | 0.884 | 50.5% | 1.5% |
| Fair test (8) | **0.5** | **0.930** | **77.5%** | **5.7%** |
| Used for tuning (4) | 0.4 | 0.923 | 20.3% | 1.0% |
| Used for tuning (4) | **0.5** | **0.946** | **70.0%** | **5.0%** |

Part of the gain is a trade: the kit now accepts more false alarms. `setup --false-alarms` moves that balance.

### Known weak spots

- Several small pieces in one photo, such as macaroni and capsules. Photographing pieces one by one should help, but this has not been tested.
- Defects that cover only a few pixels at 384 x 384.

### Repeat it

```bash
python benchmarks/visa.py data/visa
```

The script explains which files it needs. Raw numbers: [visa.json](../benchmarks/results/visa.json) and, for version 0.4, [visa_v0.4.0.json](../benchmarks/results/visa_v0.4.0.json).

## Explaining defects with AI: a first look

This is **not** a fair test yet. The instructions for the AI were improved on these same photos: 17 failed metal nuts from MVTec AD, with a manual written for this purpose and version 0.3 of the kit.

| Gemini 3.1 Flash-Lite picked the right manual section | Result |
| --- | --- |
| First choice | 15 of 17 |
| First or second choice | 16 of 17 |
| Tokens per part | about 1,700 |
| Cost per part at paid prices | about $0.0005 |

Three more defects of the 20 tried had passed inspection, so they were never sent. OpenAI, Claude and local models are supported, but have only been tested against a stand-in server.

Repeat it on your own parts with `benchmarks/explain_accuracy.py`.

## Data

- VisA: Zou et al., "SPot-the-Difference Self-Supervised Pre-training for Anomaly Detection and Segmentation", ECCV 2022. CC BY 4.0.
- MVTec AD: Bergmann et al., CVPR 2019. CC BY-NC-SA 4.0, non-commercial. Used for development only; no photos are included here.
