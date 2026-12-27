"""The inspection model: PatchCore, learned from GOOD photos only.

1. Every good photo becomes a grid of patch features.
2. A small, representative subset (coreset) is kept as the "memory bank".
3. Each patch of a new photo is compared with its nearest neighbour in the bank.
   Far from everything seen on good parts = unusual. The worst patch is the photo's score.
4. The pass/fail limit is set from good photos the bank had NOT seen.

Reference: Roth et al., "Towards Total Recall in Industrial Anomaly Detection", CVPR 2022.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from .features import FeatureExtractor
from .images import open_image, to_tensor

MIN_PHOTOS = 5
ADVISED_PHOTOS = 20


@dataclass
class ModelConfig:
    backbone: str = "wide_resnet50_2"
    feature_dim: int = 384
    image_size: int = 384
    coreset_ratio: float = 0.1
    min_coreset: int = 2_000
    max_coreset: int = 10_000
    max_patches: int = 120_000  # random share the coreset is chosen from: much faster, same accuracy
    max_photos: int = 300  # keeps memory use safe on an 8 GB laptop
    false_alarms: float = 5.0  # percent of good parts the user accepts as false alarms; lower misses more defects
    blur_sigma: float = 4.0  # at 256 pixels, scaled with the image size
    pretrained: bool = True
    seed: int = 0


def pick_device() -> torch.device:
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def greedy_coreset(features: torch.Tensor, n_select: int, seed: int = 0, projection_dim: int = 128) -> torch.Tensor:
    """Indices of n_select rows that cover the feature space (k-center greedy)."""
    n = len(features)
    if n_select >= n:
        return torch.arange(n, device=features.device)
    gen = torch.Generator().manual_seed(seed)
    if features.shape[1] > projection_dim:  # distances survive a random projection and get much cheaper
        proj = torch.randn(features.shape[1], projection_dim, generator=gen) / projection_dim**0.5
        features = features @ proj.to(features.device)
    sq = (features * features).sum(dim=1)
    chosen = torch.empty(n_select, dtype=torch.long, device=features.device)
    nearest = torch.full((n,), float("inf"), device=features.device)
    idx = torch.randint(n, (1,), generator=gen).to(features.device)[0]
    for i in range(n_select):
        chosen[i] = idx
        nearest = torch.minimum(nearest, sq - 2 * (features @ features[idx]) + sq[idx])
        idx = nearest.argmax()
    return chosen


def safe_limit(scores: np.ndarray, false_alarms: float) -> float:
    """Limit that keeps false alarms near the wanted percentage, also when there are few photos.
    The rank is rounded up as in conformal prediction, because a small sample rarely holds the extreme cases."""
    n = len(scores)
    rank = min(n, int(np.ceil((n + 1) * (1 - false_alarms / 100))))
    return float(np.sort(scores)[rank - 1])


def _outliers(scores: np.ndarray) -> list[int]:
    """Photos that score far above the others, highest first."""
    med = np.median(scores)
    spread = 1.4826 * np.median(np.abs(scores - med)) + 1e-9
    limit = max(med + 5 * spread, 1.15 * med)
    return [int(i) for i in np.argsort(-scores) if scores[i] > limit]


def gaussian_blur(maps: torch.Tensor, sigma: float) -> torch.Tensor:
    radius = int(4 * sigma + 0.5)
    x = torch.arange(-radius, radius + 1, dtype=maps.dtype)
    k = torch.exp(-(x**2) / (2 * sigma**2))
    k = k / k.sum()
    m = maps.unsqueeze(1)
    m = F.conv2d(F.pad(m, (radius, radius, 0, 0), mode="reflect"), k.view(1, 1, 1, -1))
    m = F.conv2d(F.pad(m, (0, 0, radius, radius), mode="reflect"), k.view(1, 1, -1, 1))
    return m.squeeze(1)


class InspectionModel:
    def __init__(self, config: ModelConfig | None = None):
        self.config = config or ModelConfig()
        self.device = pick_device()
        self.extractor = FeatureExtractor(
            self.config.backbone, self.config.feature_dim, self.config.pretrained
        ).to(self.device)
        self.bank: torch.Tensor | None = None
        self.threshold = 0.0
        self.aspect = 1.0  # width / height of the good photos
        self.reference: Path | None = None
        self.info: dict = {}

    # ---------- learning ----------
    def fit(self, paths: list[Path], progress: Callable[[str], None] = lambda _: None) -> dict:
        cfg = self.config
        found = len(paths)
        if found > cfg.max_photos:
            paths = [paths[i] for i in np.linspace(0, found - 1, cfg.max_photos).astype(int)]
        feats, used, aspects, unreadable = [], [], [], []
        for i, p in enumerate(paths, 1):
            try:
                img = open_image(p)
            except (OSError, ValueError):
                unreadable.append(str(p))
                continue
            aspects.append(img.width / img.height)
            feats.append(self.features(img).half())  # half precision: half the memory
            used.append(p)
            if i % 20 == 0:
                progress(f"read {i}/{len(paths)} photos")
        n = len(used)
        if n < MIN_PHOTOS:
            raise ValueError(f"Need at least {MIN_PHOTOS} readable good photos, found {n}. "
                             f"{ADVISED_PHOTOS} or more is better.")
        feats = torch.stack(feats)
        self.aspect = float(np.median(aspects))

        progress("setting the pass/fail limit")
        order = np.random.default_rng(cfg.seed).permutation(n)
        # Every photo is checked by a bank that did not contain it, so the limit rests on all of them.
        scores = np.zeros(n)
        for held in np.array_split(order, 3 if n >= 100 else 5):
            scores[held] = self._scores(feats[held], self._build_bank(feats[np.setdiff1d(order, held)]))
        self.bank = self._build_bank(feats)

        # A defective photo hidden among the good ones would raise the limit and let real defects through,
        # so photos that stand out are reported to the user and left out here.
        odd = _outliers(scores)
        self.threshold = safe_limit(np.delete(scores, odd), cfg.false_alarms)
        suspects = [str(used[i]) for i in odd]
        self.reference = used[int(np.argmin(scores))]  # the most typical good photo
        self.info = {"photos_found": found, "photos_used": n, "threshold": round(self.threshold, 4),
                     "unreadable": unreadable, "suspect_photos": suspects}
        return self.info

    def _build_bank(self, feats: torch.Tensor) -> torch.Tensor:
        flat = feats.reshape(-1, feats.shape[-1])
        cfg = self.config
        if len(flat) > cfg.max_patches:
            flat = flat[torch.randperm(len(flat), generator=torch.Generator().manual_seed(cfg.seed))[: cfg.max_patches]]
        flat = flat.float()
        n = int(min(max(len(flat) * cfg.coreset_ratio, cfg.min_coreset), cfg.max_coreset))
        return flat[greedy_coreset(flat.to(self.device), n, cfg.seed).cpu()]

    # ---------- scoring ----------
    def features(self, img) -> torch.Tensor:
        x = to_tensor(img, self.config.image_size).unsqueeze(0).to(self.device)
        return self.extractor(x)[0].cpu()

    def _patch_distances(self, feats: torch.Tensor, bank: torch.Tensor) -> torch.Tensor:
        flat, bank = feats.reshape(-1, feats.shape[-1]).float().to(self.device), bank.to(self.device)
        d = torch.cat([torch.cdist(c, bank).min(dim=1).values for c in flat.split(2048)])
        return d.reshape(feats.shape[:-1]).cpu()

    def _scores(self, feats: torch.Tensor, bank: torch.Tensor) -> np.ndarray:
        return self._patch_distances(feats, bank).flatten(1).max(dim=1).values.numpy()

    def score(self, img) -> tuple[float, np.ndarray]:
        """Score of one photo and its heatmap (image_size x image_size)."""
        return self.measure(img)[:2]

    def measure(self, img) -> tuple[float, np.ndarray, np.ndarray]:
        """Score, heatmap, and a grid that says for each patch whether it is above the limit."""
        if self.bank is None:
            raise RuntimeError("This model has not learned a product yet.")
        d = self._patch_distances(self.features(img), self.bank)
        size = self.config.image_size
        heat = F.interpolate(d[None, None], size=(size, size), mode="bilinear", align_corners=False)[0]
        heat = gaussian_blur(heat, self.config.blur_sigma * size / 256)[0].numpy()
        return float(d.max()), heat, (d >= self.threshold).numpy()

    # ---------- save / load ----------
    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        if self.reference:
            small = open_image(self.reference)
            small.thumbnail((512, 512))
            small.save(folder / "reference.jpg", quality=90)
        bank = self.bank.numpy().astype(np.float32)
        np.savez(folder / "bank.npz", bank=bank)
        fingerprint = hashlib.sha256(bank.tobytes() + json.dumps(asdict(self.config)).encode()).hexdigest()[:16]
        meta = {"config": asdict(self.config), "threshold": self.threshold, "aspect": self.aspect,
                "fingerprint": fingerprint, "info": self.info}
        (folder / "model.json").write_text(json.dumps(meta, indent=2))

    @classmethod
    def load(cls, folder: Path) -> InspectionModel:
        meta = json.loads((folder / "model.json").read_text())
        known = {f.name for f in fields(ModelConfig)}  # products made by older versions still load
        model = cls(ModelConfig(**{k: v for k, v in meta["config"].items() if k in known}))
        with np.load(folder / "bank.npz", allow_pickle=False) as z:  # plain numbers only, no code can hide here
            model.bank = torch.from_numpy(z["bank"])
        model.threshold, model.aspect, model.info = meta["threshold"], meta["aspect"], meta["info"]
        return model
