"""Export a reviewed UTMOS22-strong SpeechMOS checkout to a portable CPU artifact."""
import argparse
from pathlib import Path
import torch


class AudioAt16k(torch.nn.Module):
    def __init__(self, predictor):
        super().__init__()
        self.predictor = predictor

    def forward(self, waveform):
        return self.predictor(waveform, 16000)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("speechmos_checkout", type=Path)
    p.add_argument("destination", type=Path)
    args = p.parse_args()
    # Run once on a provisioned build machine. Upstream may download its published weights.
    predictor = torch.hub.load(str(args.speechmos_checkout), "utmos22_strong", source="local")
    wrapper = AudioAt16k(predictor.eval().cpu()).eval()
    with torch.inference_mode():
        example = torch.randn(1, 32000)*0.05
        traced = torch.jit.trace(wrapper, example, check_trace=False)
        for seconds in (1, 3, 7):
            x = torch.randn(1, seconds*16000)*0.05
            torch.testing.assert_close(traced(x), wrapper(x), rtol=1e-3, atol=1e-3)
    args.destination.mkdir(parents=True, exist_ok=True)
    traced.save(str(args.destination/"utmos.pt"))


if __name__ == "__main__":
    main()
