"""Greedy CUDA-graph decoder for the pinned MOSS model, with HF fallback.

No weights, prompts or token selection rules change. CPU and unsupported
generation settings continue through the original Transformers generator.
"""
from collections import OrderedDict


def left_pad_inputs(inputs, pad_id):
    """The bundled processor pads on the right; decoder-only batches need left padding."""
    import torch
    result = dict(inputs)
    ids, mask = inputs["input_ids"], inputs["attention_mask"]
    padded = torch.full_like(ids, pad_id)
    attention = torch.zeros_like(mask)
    for row in range(ids.shape[0]):
        tokens = ids[row][mask[row].bool()]
        padded[row, -len(tokens):] = tokens
        attention[row, -len(tokens):] = 1
    result.update(input_ids=padded, attention_mask=attention)
    return result


class GraphEntry:
    def __init__(self, model, batch, cache_length, budget, eos):
        import torch
        from transformers.cache_utils import StaticCache
        self.model = model
        self.cache = StaticCache(config=model.config.text_config, max_cache_len=cache_length)
        device = next(model.parameters()).device
        self.input = torch.zeros((batch, 1), dtype=torch.long, device=device)
        self.position = torch.zeros((batch, 1), dtype=torch.long, device=device)
        self.output = torch.zeros((batch, budget), dtype=torch.long, device=device)
        self.index = torch.ones(1, dtype=torch.long, device=device)
        self.keys = torch.arange(cache_length, device=device)
        self.key_padding = torch.ones((batch, cache_length), dtype=torch.bool, device=device)
        self.finished = torch.zeros(batch, dtype=torch.bool, device=device)
        self.eos = torch.tensor(eos, dtype=torch.long, device=device)
        self.graph = None

    def prepare(self, inputs):
        import torch
        from transformers.cache_utils import DynamicCache
        mask = inputs["attention_mask"]
        length = mask.shape[-1]
        self.key_padding.fill_(True)
        self.key_padding[:, :length].copy_(mask.bool())
        positions = mask.long().cumsum(-1) - 1
        positions.masked_fill_(mask == 0, 1)
        # Preserve the original dynamic-cache prefill computation; only the
        # one-token decode loop uses fixed-address CUDA graph buffers.
        dynamic = DynamicCache(config=self.model.config.text_config)
        outputs = self.model(**inputs, position_ids=positions,
            past_key_values=dynamic, use_cache=True, logits_to_keep=1, return_dict=True)
        for destination, source in zip(self.cache.layers, dynamic.layers):
            if not destination.is_initialized:
                destination.lazy_initialization(source.keys, source.values)
            destination.reset()
            destination.keys[:, :, :length].copy_(source.keys)
            destination.values[:, :, :length].copy_(source.values)
            destination.cumulative_length.fill_(length)
        first = outputs.logits[:, -1].argmax(-1)
        self.output[:, 0].copy_(first)
        self.input.copy_(first[:, None])
        self.position.copy_(mask.sum(-1)[:, None])
        self.index.fill_(1)
        self.finished.copy_((first[:, None] == self.eos).any(-1))

    def step(self):
        # All changing positions and token writes stay in device tensors.
        mask = (self.keys <= self.cache.layers[0].cumulative_length)[None, :] & self.key_padding
        out = self.model(input_ids=self.input, attention_mask={"full_attention": mask[:, None, None, :]},
            position_ids=self.position, past_key_values=self.cache, use_cache=True,
            logits_to_keep=1, return_dict=True)
        following = out.logits[:, -1].argmax(-1)
        self.output.index_copy_(1, self.index, following[:, None])
        self.input.copy_(following[:, None])
        self.position.add_(1)
        self.index.add_(1)
        self.finished.logical_or_((following[:, None] == self.eos).any(-1))

    def capture(self, inputs):
        import torch
        stream = torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream):
            for _ in range(3):
                self.step()
        torch.cuda.current_stream().wait_stream(stream)
        self.graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(self.graph):
            self.step()
        # Warmup and capture consume tokens; refill the original prompt exactly.
        self.prepare(inputs)


class GreedyGraphDecoder:
    def __init__(self, model):
        self.model = model
        self.entries = OrderedDict()
        self.disabled = False
        self.last_error = ""
        self.calls = self.captures = self.fallbacks = 0

    def supported(self):
        c = self.model.generation_config
        return ((getattr(c, "num_beams", None) or 1) == 1 and not getattr(c, "do_sample", False)
            and (getattr(c, "repetition_penalty", None) or 1.0) == 1.0
            and not any(getattr(c, key, None) for key in ("bad_words_ids", "forced_bos_token_id",
                "forced_eos_token_id", "suppress_tokens", "begin_suppress_tokens", "min_new_tokens"))
            and (getattr(c, "min_length", None) or 0) == 0)

    def decode(self, inputs, cancel, max_new_tokens=4096):
        import torch
        from .engine import check_cancel
        if self.disabled or inputs["input_ids"].device.type != "cuda" or not self.supported():
            return None
        budget = min(512, max_new_tokens)
        batch, prefix = inputs["input_ids"].shape
        length = ((prefix + 63) // 64) * 64 + budget
        eos = self.model.generation_config.eos_token_id
        eos = [eos] if isinstance(eos, int) else eos
        if not eos or budget < 8:
            return None
        key = (batch, length, budget)
        try:
            with torch.inference_mode():
                entry = self.entries.pop(key, None)
                if entry is None:
                    # Bound graph/KV memory even when prompt lengths vary.
                    while len(self.entries) >= 2:
                        self.entries.popitem(last=False)
                    entry = GraphEntry(self.model, batch, length, budget, eos)
                    entry.prepare(inputs)
                    entry.capture(inputs)
                    self.captures += 1
                else:
                    entry.prepare(inputs)
                self.entries[key] = entry
                produced = 1
                while produced < budget and not bool(entry.finished.all().item()):
                    check_cancel(cancel)
                    count = min(8, budget - produced)
                    for _ in range(count):
                        entry.graph.replay()
                    produced += count
                check_cancel(cancel)
                if not bool(entry.finished.all().item()):
                    self.fallbacks += 1
                    return None
                tokens = entry.output[:, :produced].cpu().tolist()
                rows = []
                for row in tokens:
                    end = next((i + 1 for i, token in enumerate(row) if token in eos), len(row))
                    rows.append(row[:end])
                self.calls += 1
                return rows
        except Exception as exc:
            from .engine import Cancelled
            if isinstance(exc, Cancelled):
                raise
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.disabled = True
            self.entries.clear()
            self.fallbacks += 1
            return None
