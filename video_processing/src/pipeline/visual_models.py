"""
The visual models, by family: SigLIP2 through Hugging Face transformers, PeskaVLP through
pipeline/peskavlp.py.

Each loads two ways, for the two sides of retrieval. The image side is for the embed stage and is
shaped like a Hugging Face image processor and vision tower, so embed.embed_images treats both
alike. The text side is for the search engine: a function from query strings to unit vectors, which
also knows how much of a string the model reads.
"""

from types import SimpleNamespace

from pipeline import device, peskavlp

# The name a model's results go by in the fusion and on the result badges. SigLIP2 is "visual".
SIGNALS = {peskavlp.NAME: "peskavlp"}


def family(name: str) -> str:
    if name == peskavlp.NAME:
        return "peskavlp"
    return "hf"


def signal_name(name: str) -> str:
    return SIGNALS.get(name, "visual")


class FramePreprocess:
    """
    Resizes, crops and normalises decoded keyframes (uint8, channels x height x width) on the
    model's device, the way the model's own transform does on a PIL image. Called like a Hugging
    Face image processor, which is how embed.embed_images calls it.
    """

    def __init__(self, resize, crop, mean, std, interpolation):
        self.resize, self.crop = resize, crop
        self.mean, self.std = list(mean), list(std)
        self.interpolation = interpolation

    def __call__(self, images, return_tensors="pt", device="cpu"):
        import torch
        from torchvision.transforms.v2 import functional as F
        from transformers import BatchFeature

        frames = []
        for image in images:
            frame = image.to(device, torch.float32)
            frame = F.resize(frame, self.resize, interpolation=self.interpolation, antialias=True)
            frames.append(F.center_crop(frame, self.crop).clamp(0, 255))
        pixels = F.normalize(torch.stack(frames) / 255, self.mean, self.std)
        return BatchFeature({"pixel_values": pixels})


class _Pooled:
    """A vision encoder called the way embed.embed_images calls a Hugging Face vision tower."""

    def __init__(self, encode):
        self.encode = encode

    def __call__(self, pixel_values):
        return SimpleNamespace(pooler_output=self.encode(pixel_values))


def peskavlp_processor() -> FramePreprocess:
    """The whole frame, squashed to peskavlp.SIZE square, normalised the way PeskaVLP was trained."""
    from torchvision.transforms import InterpolationMode

    return FramePreprocess([peskavlp.SIZE, peskavlp.SIZE], peskavlp.SIZE, peskavlp.MEAN,
                           peskavlp.STD, InterpolationMode.BILINEAR)


def load_image_side(name: str, dev: str):
    """(processor, vision) for the embed stage."""
    kind, dtype = family(name), device.pick_dtype(dev)
    if kind == "peskavlp":
        return peskavlp_processor(), _Pooled(peskavlp.ImageEncoder(dev, dtype))

    from transformers import AutoModel, AutoProcessor

    # The whole checkpoint, then its vision tower. Loading Siglip2VisionModel directly would skip
    # the text weights, but this checkpoint's config type is siglip_vision_model, so transformers
    # reports mismatched patch and position embeddings and offers to reinitialise them at random.
    # It raises today; relying on that is one ignore_mismatched_sizes default away from embedding
    # millions of keyframes with random weights.
    processor = AutoProcessor.from_pretrained(name)
    model = AutoModel.from_pretrained(name, dtype=dtype)
    return processor, model.vision_model.to(dev).eval()


def chars_read(tokenizer, text: str, max_tokens: int, **padding) -> int:
    """
    How many characters of `text` a text tower reads before its token limit cuts the rest off, never
    ending inside a word. `padding` has to be what the encoding call uses: a fast tokenizer keeps the
    last call's settings, and another request may be encoding at the same moment.
    """
    offsets = tokenizer([text], truncation=True, max_length=max_tokens,
                        return_offsets_mapping=True, **padding)["offset_mapping"][0]
    read = max((end for _, end in offsets), default=0)
    if not text[read:].strip():
        return len(text)
    while 0 < read and not text[read - 1].isspace() and not text[read].isspace():
        read -= 1
    return read


class TextSide:
    """Called with query strings it returns an (n, dims) float32 array of unit vectors."""

    def __init__(self, run, tokenizer, max_tokens: int):
        self.run, self.tokenizer, self.max_tokens = run, tokenizer, max_tokens

    def __call__(self, texts):
        vectors = self.run(texts).float()
        return (vectors / vectors.norm(p=2, dim=-1, keepdim=True)).cpu().numpy()

    def chars_read(self, text: str) -> int:
        return chars_read(self.tokenizer, text, self.max_tokens, padding="max_length")


def load_text_side(name: str, dev: str) -> TextSide:
    """The query side of a visual model."""
    import torch

    kind, dtype = family(name), device.pick_dtype(dev)
    if kind == "peskavlp":
        encoder = peskavlp.TextEncoder(dev, dtype)
        return TextSide(encoder, encoder.tokenizer, peskavlp.TEXT_MAX_TOKENS)

    from transformers import AutoModel, AutoProcessor

    processor = AutoProcessor.from_pretrained(name)
    full = AutoModel.from_pretrained(name, dtype=dtype)
    tower = full.text_model.to(dev).eval()
    # The projection head lives outside text_model on SigLIP, so keep whichever exists.
    head = getattr(full, "text_projection", None)
    head = head.to(dev) if head is not None else None
    max_tokens = full.config.text_config.max_position_embeddings
    del full

    def run(texts):
        inputs = processor(text=list(texts), return_tensors="pt", padding="max_length",
                           truncation=True, max_length=max_tokens).to(dev)
        # The processor hands the vision tower's keys over too; the text tower rejects them.
        inputs = {k: v for k, v in inputs.items() if k in ("input_ids", "attention_mask")}
        with torch.no_grad():
            output = tower(**inputs)
            # transformers 5.x returns an output object here, not a tensor.
            vectors = output.pooler_output if hasattr(output, "pooler_output") else output[1]
            return head(vectors) if head is not None else vectors

    return TextSide(run, processor.tokenizer, max_tokens)
