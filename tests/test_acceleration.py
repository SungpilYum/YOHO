from concurrent.futures import Future
from threading import Event
import torch

from yoho.fast_decode import GreedyGraphDecoder, left_pad_inputs
from yoho.moss import window_groups
from yoho.speaker_process import SpeakerTask


def test_first_window_is_unbatched_and_later_windows_keep_order():
    windows = [(0, 25), (25, 50), (50, 75), (75, 100), (100, 125), (125, 144)]
    batches = window_groups(windows, 2)
    assert [len(batch) for batch in batches] == [1, 2, 2, 1]
    assert [item for batch in batches for item in batch] == list(enumerate(windows))
    assert window_groups([], 2) == []


def test_left_padding_preserves_tokens_and_audio_mapping():
    batch = {"input_ids": torch.tensor([[11, 12, 0], [21, 22, 23]]),
             "attention_mask": torch.tensor([[1, 1, 0], [1, 1, 1]]),
             "audio_chunk_mapping": torch.tensor([0, 1])}
    converted = left_pad_inputs(batch, 0)
    assert converted["input_ids"].tolist() == [[0, 11, 12], [21, 22, 23]]
    assert converted["attention_mask"].tolist() == [[0, 1, 1], [1, 1, 1]]
    assert converted["audio_chunk_mapping"] is batch["audio_chunk_mapping"]
    assert batch["input_ids"].tolist()[0] == [11, 12, 0]


def test_cpu_decoder_returns_reference_fallback_without_loading_cuda():
    from types import SimpleNamespace
    model = SimpleNamespace(generation_config=SimpleNamespace())
    decoder = GreedyGraphDecoder(model)
    assert decoder.decode({"input_ids": torch.tensor([[1]])}, Event()) is None


def test_speaker_task_propagates_cancellation_to_the_child_event():
    cancel, child = Event(), Event()
    cancel.set()
    future = Future()
    future.set_result(["finished"])
    task = SpeakerTask(future, child, cancel)
    assert task.result() == ["finished"]
    assert child.is_set()
