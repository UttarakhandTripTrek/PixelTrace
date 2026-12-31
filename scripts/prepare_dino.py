"""Export a local DINOv2 Safetensors checkout as a PixelTrace exported encoder."""

import argparse
from pathlib import Path

import torch
from transformers import Dinov2Model


class ClassToken(torch.nn.Module):
    def __init__(self, backbone):
        super().__init__()
        self.backbone = backbone

    def forward(self, pixels):
        return self.backbone(pixel_values=pixels, return_dict=False)[0][:, 0, :]


def export_encoder(source, output):
    if output.exists():
        raise ValueError(f"output already exists: {output}")
    backbone = Dinov2Model.from_pretrained(
        str(source.resolve(strict=True)),
        local_files_only=True,
        use_safetensors=True,
        attn_implementation="eager",
    )
    model = ClassToken(backbone.eval()).eval()
    torch.set_num_threads(min(4, torch.get_num_threads()))
    with torch.inference_mode():
        example = torch.zeros(2, 3, 224, 224)
        exported = torch.export.export(
            model,
            (example,),
            dynamic_shapes={"pixels": {0: torch.export.Dim.AUTO}},
            strict=False,
        )
        encoder = exported.module()
        expected = model(example)
        actual = encoder(example)
        if expected.ndim != 2 or not torch.allclose(actual, expected, atol=1e-5, rtol=1e-5):
            raise ValueError("exported encoder does not match the original DINOv2 model")
        torch.export.save(exported, str(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="local directory with DINOv2 config and safetensors")
    parser.add_argument("output", type=Path, help="new exported encoder .pt file")
    args = parser.parse_args()
    export_encoder(args.source, args.output)
