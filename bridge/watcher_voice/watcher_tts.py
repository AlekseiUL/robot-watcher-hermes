"""CPU rendering for the checksum-pinned Silero Russian model."""

import re
import textwrap


def split_text(text, limit):
    chunk = ""
    for sentence in re.split(r"(?<=[.!?…])\s+", " ".join(text.split())):
        for part in textwrap.wrap(sentence, width=limit, break_on_hyphens=False):
            if chunk and len(chunk) + len(part) + 1 > limit:
                yield chunk
                chunk = ""
            chunk = (chunk + " " + part).strip()
    if chunk:
        yield chunk


def synthesize_long_text(torch, model, text, voice, sample_rate, limit):
    blocks = []
    for part in split_text(text, limit):
        samples = model.apply_tts(
            text=part, speaker=voice, sample_rate=sample_rate, put_accent=True, put_yo=True
        )
        blocks.append(samples.detach().cpu().reshape(-1))
    if not blocks:
        raise ValueError("No speech to render")
    return torch.cat(blocks).numpy()
