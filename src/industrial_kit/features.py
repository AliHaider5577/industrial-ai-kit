"""Patch features from the middle layers of a CNN pretrained on ImageNet.

layer2 sees small details, layer3 sees a little more context. Both are averaged with their
neighbours, put on the same grid and joined into one vector per image patch.
"""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F
import torchvision.models as tvm

BACKBONES = {
    "resnet18": (tvm.resnet18, tvm.ResNet18_Weights.IMAGENET1K_V1),
    # Pinned, not DEFAULT: a silent weight update would make saved products useless.
    "wide_resnet50_2": (tvm.wide_resnet50_2, tvm.Wide_ResNet50_2_Weights.IMAGENET1K_V2),
}


class FeatureExtractor(nn.Module):
    def __init__(self, backbone: str, feature_dim: int, pretrained: bool = True):
        super().__init__()
        if backbone not in BACKBONES:
            raise ValueError(f"Unknown backbone {backbone}. Choose from {list(BACKBONES)}")
        builder, weights = BACKBONES[backbone]
        with torch.random.fork_rng(devices=[]):  # untrained weights (tests only) must be repeatable
            torch.manual_seed(0)
            net = builder(weights=weights if pretrained else None)
        self.stem = nn.Sequential(net.conv1, net.bn1, net.relu, net.maxpool, net.layer1)
        self.layer2, self.layer3 = net.layer2, net.layer3
        self.feature_dim = feature_dim
        self.requires_grad_(False)
        self.eval()

    @torch.no_grad()
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """(B, 3, H, W) -> (B, h, w, feature_dim)"""
        f2 = self.layer2(self.stem(x))
        f3 = self.layer3(f2)
        f2, f3 = (F.avg_pool2d(f, 3, stride=1, padding=1) for f in (f2, f3))
        f3 = F.interpolate(f3, size=f2.shape[-2:], mode="bilinear", align_corners=False)
        out = torch.cat([f2, f3], dim=1).permute(0, 2, 3, 1)
        b, h, w, c = out.shape
        if c == self.feature_dim:
            return out
        # .cpu(): this pooling is not available on Apple GPUs when sizes do not divide evenly
        flat = out.reshape(-1, 1, c)
        if c % self.feature_dim:
            flat = flat.cpu()
        return F.adaptive_avg_pool1d(flat, self.feature_dim).reshape(b, h, w, self.feature_dim)
