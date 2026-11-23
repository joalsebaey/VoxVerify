"""Prepare a local checkpoint and add its pinned descriptor to an operator registry."""
import argparse
import json
import re
import tempfile
from pathlib import Path

from . import models, perceptual


def from_hub(kind, source, revision, root):
    from huggingface_hub import HfApi
    info = HfApi().model_info(source, revision=revision)
    commit = info.sha
    if not re.fullmatch(r"[a-f0-9]{40}", commit or ""):
        raise ValueError("Could not resolve an immutable Hub revision")
    target = root.resolve() / source.replace("/", "--") / commit / kind
    if target.is_dir():
        return target, commit
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        build = Path(temp) / "checkpoint"
        if kind == "sentence-transformer":
            from sentence_transformers import SentenceTransformer
            net = SentenceTransformer(source, revision=commit, device="cpu", trust_remote_code=False,
                                      model_kwargs={"use_safetensors": True})
            net.save_pretrained(str(build), safe_serialization=True)
        else:
            from transformers import AutoFeatureExtractor, AutoModel, WavLMForXVector
            cls = WavLMForXVector if kind == "wavlm-xvector" else AutoModel
            net = cls.from_pretrained(source, revision=commit, trust_remote_code=False, weights_only=True)
            net.save_pretrained(build, safe_serialization=True)
            AutoFeatureExtractor.from_pretrained(
                source, revision=commit, trust_remote_code=False).save_pretrained(build)
        build.rename(target)
    return target, commit


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("id", help="Local ID shown when creating an evaluation")
    p.add_argument("kind", choices=sorted(set(perceptual.FAMILIES) - {"dnsmos-p808"}))
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--local", type=Path, help="Existing inference-ready checkpoint directory")
    src.add_argument("--hub", help="Upstream Hugging Face model ID")
    p.add_argument("--revision", help="Local release label or upstream commit, tag or branch")
    p.add_argument("--root", type=Path, default=Path("metric-checkpoints"))
    p.add_argument("--registry", type=Path, default=Path("metrics.local.json"))
    p.add_argument("--device", default="cpu")
    p.add_argument("--layer", type=int, default=9)
    args = p.parse_args()
    if not re.fullmatch(r"[\w.-]{1,64}", args.id) or args.id == "dnsmos-p808":
        p.error("Choose a unique metric ID")
    if args.hub:
        if args.kind not in ("sentence-transformer", "wavlm-xvector", "ssl-frames"):
            p.error("Use --local with this checkpoint kind")
        path, revision = from_hub(args.kind, args.hub, args.revision or "main", args.root)
    else:
        if not args.revision:
            p.error("--revision is required for a local checkpoint")
        path, revision = args.local.resolve(), args.revision
    cfg = {"kind": args.kind, "path": str(path), "revision": revision, "device": args.device,
           "snapshot_sha256": models.snapshot_fingerprint(path)}
    if args.kind == "ssl-frames":
        cfg["layer"] = args.layer
    registry = args.registry.resolve()
    registry.parent.mkdir(parents=True, exist_ok=True)
    entries = json.loads(registry.read_text(encoding="utf-8")) if registry.exists() else {}
    entries[args.id] = cfg
    with tempfile.NamedTemporaryFile(dir=registry.parent, mode="w", encoding="utf-8", delete=False) as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)
        f.write("\n")
        tmp = Path(f.name)
    try:
        tmp.replace(registry)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"{args.id} · {revision}\nSHA-256 {cfg['snapshot_sha256']}\nVX_METRICS_FILE={registry}")


if __name__ == "__main__":
    main()
