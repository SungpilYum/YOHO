import torch
from yoho import runtime
from yoho.runtime import device_spec


def test_cuda_bundle_uses_cpu_on_unsupported_older_gpu(monkeypatch):
    monkeypatch.delenv('YOHO_DEVICE',raising=False)
    monkeypatch.setattr(torch.cuda,'is_available',lambda:True)
    monkeypatch.setattr(torch.cuda,'get_device_capability',lambda:(6,1))
    assert device_spec()==('cpu',torch.float32)


def test_supported_gpu_selects_precision_and_cpu_override_is_respected(monkeypatch):
    monkeypatch.delenv('YOHO_DEVICE',raising=False)
    monkeypatch.setattr(torch.cuda,'is_available',lambda:True)
    monkeypatch.setattr(torch.cuda,'get_device_capability',lambda:(8,6))
    monkeypatch.setattr(torch.cuda,'is_bf16_supported',lambda:False)
    assert device_spec()==('cuda',torch.float16)
    monkeypatch.setenv('YOHO_DEVICE','cpu');assert device_spec()==('cpu',torch.float32)


def test_apple_silicon_uses_mps_only_when_available_and_enabled(monkeypatch):
    monkeypatch.delenv('YOHO_DEVICE', raising=False)
    monkeypatch.setattr(runtime.sys, 'platform', 'darwin')
    monkeypatch.setattr(runtime.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(torch.cuda, 'is_available', lambda: False)
    monkeypatch.setattr(torch.backends.mps, 'is_available', lambda: True)
    assert device_spec() == ('mps', torch.bfloat16)
    assert device_spec(allow_mps=False) == ('cpu', torch.float32)
    monkeypatch.setenv('YOHO_DEVICE', 'cpu')
    assert device_spec() == ('cpu', torch.float32)
    monkeypatch.setenv('YOHO_DEVICE', 'mps')
    monkeypatch.setattr(torch.backends.mps, 'is_available', lambda: False)
    assert device_spec() == ('cpu', torch.float32)
