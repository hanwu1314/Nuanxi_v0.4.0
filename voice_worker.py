"""Independent local Qwen3-ASR / OmniVoice worker. No ComfyUI server, no remote audio."""
import os
# Never auto-download weights in this worker.
os.environ["HF_HUB_OFFLINE"]="1"
os.environ["TRANSFORMERS_OFFLINE"]="1"
os.environ["HF_DATASETS_OFFLINE"]="1"
os.environ["HF_HUB_DISABLE_TELEMETRY"]="1"
import sys
import base64
from contextlib import contextmanager, nullcontext
import gc
import importlib.util
import io
import json
from pathlib import Path


def cpu_kernels_available(torch):
    # Windows ROCm wheels can use OpenBLAS instead of MKL for dense CPU ops.
    # Leave the normal CPU wheels and all GPU tensors on their native path.
    return (sys.platform=="win32" and not torch.backends.mkl.is_available()
            and torch.backends.mkldnn.is_available() and torch.backends.mkldnn.enabled
            and hasattr(torch.overrides,"TorchFunctionMode"))


def masked_attention(query, key, value, mask, scale):
    """FP32 inference only. Bound the score buffer even for long replies."""
    import torch
    kt=key.numpy().swapaxes(-1,-2)
    values=value.numpy()
    outputs=[]
    if scale is None:
        scale=query.shape[-1] ** -0.5
    for start in range(0,query.shape[-2],256):
        rows=slice(start,start+256)
        bias=mask if mask.shape[-2]==1 else mask[...,rows,:]
        scores=torch.from_numpy(query[...,rows,:].numpy() @ kt).mul_(scale)
        if bias.dtype==torch.bool:
            scores.masked_fill_(~bias,-torch.inf)
        else:
            scores.add_(bias)
        # Fully masked rows contribute zero, matching SDPA.
        weights=scores.softmax(dim=-1).nan_to_num_(nan=0.)
        outputs.append(torch.from_numpy(weights.numpy() @ values))
    return outputs[0] if len(outputs)==1 else torch.cat(outputs,dim=-2)


@contextmanager
def inference_kernels(device):
    """Scope CPU acceleration to this inference, without patching torch or the model."""
    import torch
    if device!="cpu" or not cpu_kernels_available(torch):
        yield
        return
    from torch.nn import functional as F

    class VoiceCPU(torch.overrides.TorchFunctionMode):
        def __torch_function__(self,func,types,args=(),kwargs=None):
            kw=kwargs or {}
            if func is F.linear and len(args)>=2:
                x,w=args[:2]
                if (x.device.type=="cpu" and x.ndim>=2 and x.numel()
                        and x.dtype==w.dtype==torch.float32 and not x.is_mkldnn):
                    return F.linear(x.to_mkldnn(),*args[1:],**kw).to_dense()
            if func is F.scaled_dot_product_attention and len(args)==3:
                q,k,v=args
                mask=kw.get("attn_mask")
                if (mask is not None and mask.ndim>=2 and q.ndim==k.ndim==v.ndim==4
                        and q.device.type=="cpu" and q.dtype==k.dtype==v.dtype==torch.float32
                        and q.shape[1]==k.shape[1]==v.shape[1] and q.shape[-2]>1
                        and not kw.get("is_causal") and not kw.get("dropout_p")
                        and kw.keys() <= {"attn_mask","scale","is_causal","dropout_p","enable_gqa"}):
                    return masked_attention(q,k,v,mask,kw.get("scale"))
            return func(*args,**kw)

    # Avoid the CPU flash-attention performance cliff for long, unmasked ASR input.
    backend=nullcontext()
    if hasattr(torch.nn,"attention") and hasattr(torch.nn.attention,"sdpa_kernel"):
        backend=torch.nn.attention.sdpa_kernel(torch.nn.attention.SDPBackend.MATH)
    with backend,VoiceCPU():
        yield


def native_asr_available():
    try:
        return importlib.util.find_spec("transformers.models.qwen3_asr") is not None
    except (ModuleNotFoundError, ValueError):
        return False


class NativeASR:
    """Support HF-native Qwen3-ASR weights in recent Transformers builds."""
    def __init__(self, path, device, dtype):
        from transformers import AutoProcessor, AutoModelForMultimodalLM
        self.processor = AutoProcessor.from_pretrained(path, local_files_only=True)
        self.model = AutoModelForMultimodalLM.from_pretrained(
            path, dtype=dtype, device_map=device, local_files_only=True
        ).eval()

    def transcribe(self, samples, rate):
        if rate != 16000:
            from math import gcd
            from scipy.signal import resample_poly
            divisor = gcd(rate, 16000)
            samples = resample_poly(samples, 16000 // divisor, rate // divisor)
        inputs = self.processor.apply_transcription_request(audio=samples, prompt="暖汐")
        inputs = inputs.to(self.model.device, self.model.dtype)
        ids = self.model.generate(**inputs, max_new_tokens=256)
        tokens = ids[:, inputs["input_ids"].shape[1]:]
        result = self.processor.decode(tokens, return_format="parsed")[0]
        return (result.get("transcription", "") if isinstance(result, dict) else str(result)).strip()


def resolve_model(path, family):
    p=Path(path).expanduser()
    if not path or not p.is_dir():raise ValueError(f"{family} 模型目录不存在，请选择包含 config.json 和权重的文件夹。")
    def valid(d):
        return (d/"config.json").is_file() and any(d.glob("*.safetensors"))
    if valid(p):return str(p.resolve())
    dirs=[d for d in p.iterdir() if d.is_dir() and valid(d)]
    if family=="Qwen3-ASR":
        dirs=[d for d in dirs if "asr" in d.name.lower() and "aligner" not in d.name.lower()]
        dirs.sort(key=lambda d: ("0.6b" not in d.name.lower(),d.name.lower()))
    else:
        dirs=[d for d in dirs if "omnivoice" in d.name.lower()]
        dirs.sort(key=lambda d: ("bf16" not in d.name.lower(),d.name.lower()))
    if not dirs:raise ValueError(f"{family} 未找到完整的本地模型（config.json + safetensors）；不会自动下载。")
    return str(dirs[0].resolve())


class Runtime:
    def __init__(self,progress=None):
        self.progress=progress
        self.model=None;self.key=None;self.prompt=None;self.prompt_key=None
    def probe(self, cfg):
        results={}
        for mod in ("torch","transformers","soundfile","qwen_asr","omnivoice"):
            try:results[mod]=bool(importlib.util.find_spec(mod))
            except Exception:results[mod]=False
        import torch
        if native_asr_available():
            results["Qwen3-ASR (Transformers)"]=True
            if not results["qwen_asr"]:
                del results["qwen_asr"]
        for mod,attr in (("omnivoice","OmniVoice"),("qwen_asr","Qwen3ASRModel"),("soundfile","read")):
            if results.get(mod):
                try:getattr(importlib.import_module(mod),attr)
                except Exception as e:results[mod]=type(e).__name__+": "+str(e)[:180]
        gpu=torch.cuda.is_available()
        name=torch.cuda.get_device_name(0) if gpu else "未通过 PyTorch 检测到 GPU"
        paths={}
        for family,k in (("Qwen3-ASR","asr_model"),("OmniVoice","tts_model")):
            try:paths[family]=resolve_model(cfg.get(k,""),family)
            except Exception as e:paths[family]=str(e)
        return {"python":sys.executable,"torch":str(torch.__version__),"hip":str(getattr(torch.version,"hip",None)),
                "gpu":name,"modules":results,"models":paths}
    def device(self, requested):
        import torch
        if requested=="cpu":return "cpu",torch.float32
        if requested=="gpu" and not torch.cuda.is_available():
            raise ValueError("当前 Python 的 PyTorch 没有检测到兼容 GPU。可改用 CPU，或选择实际运行 ComfyUI 的 Python 环境。")
        if torch.cuda.is_available():
            # fp16 is the documented portable GPU choice. ROCm/ZLUDA may expose the cuda API.
            return "cuda:0",torch.float16
        return "cpu",torch.float32
    def release(self):
        self.prompt=None;self.prompt_key=None;self.model=None;self.key=None
        gc.collect()
        if "torch" in sys.modules:
            try:
                import torch
                if torch.cuda.is_available():torch.cuda.empty_cache()
            except Exception:pass
    def model_for(self, family, cfg):
        import torch
        path=resolve_model(cfg["asr_model" if family=="Qwen3-ASR" else "tts_model"],family)
        device,dtype=self.device(cfg.get("device","auto"))
        if device=="cpu" and cpu_kernels_available(torch) and torch.get_num_threads()>6:
            torch.set_num_threads(6)
        key=(family,path,device,dtype)
        if key!=self.key:
            self.release()
            if family=="Qwen3-ASR":
                if native_asr_available() and ("-hf" in Path(path).name.lower()
                                              or not importlib.util.find_spec("qwen_asr")):
                    self.model=NativeASR(path,device,dtype)
                else:
                    from qwen_asr import Qwen3ASRModel
                    self.model=Qwen3ASRModel.from_pretrained(path,device_map=device,dtype=dtype,
                        max_inference_batch_size=1,max_new_tokens=256,local_files_only=True)
            else:
                from omnivoice import OmniVoice
                self.model=OmniVoice.from_pretrained(path,device_map=device,dtype=dtype,local_files_only=True)
            self.key=key
        return self.model
    def asr(self,cfg,data):
        import soundfile as sf
        import torch
        wav=base64.b64decode(data,validate=True)
        if not wav or len(wav)>8*1024*1024:raise ValueError("录音过长或无效。")
        samples,rate=sf.read(io.BytesIO(wav),dtype="float32")
        model=self.model_for("Qwen3-ASR",cfg)
        if getattr(samples,"ndim",1)>1:samples=samples.mean(axis=1)
        with torch.inference_mode(),inference_kernels(self.key[2]):
            if isinstance(model,NativeASR):
                return {"text":model.transcribe(samples,rate)[:1000]}
            result=model.transcribe(audio=(samples,rate),language=None)
        return {"text":str(result[0].text).strip()[:1000] if result else ""}
    def tts(self,cfg,text):
        import torch
        import soundfile as sf
        ref=Path(cfg.get("reference",""))
        ref_text=cfg.get("ref_text","").strip()
        if not ref.is_file():raise ValueError("请选择本地参考音频 WAV/MP3。")
        if not ref_text:raise ValueError("请输入参考音频实际说出的文字，避免另加载 Whisper。")
        if not text.strip() or len(text)>500:raise ValueError("朗读文字须为 1–500 字。")
        step=max(8,min(64,int(cfg.get("steps",16))))
        speed=max(.7,min(2.,float(cfg.get("speed",1.3))))
        model=self.model_for("OmniVoice",cfg)
        key=(str(ref.resolve()),ref.stat().st_mtime_ns,ref_text)
        with torch.inference_mode(),inference_kernels(self.key[2]):
            kwargs={"text":text,"num_step":step,"speed":speed,"guidance_scale":2.0}
            if hasattr(model,"create_voice_clone_prompt"):
                import inspect
                parameters=inspect.signature(model.generate).parameters
                reusable="voice_clone_prompt" in parameters or any(p.kind==inspect.Parameter.VAR_KEYWORD for p in parameters.values())
            else:reusable=False
            if reusable:
                if self.prompt_key!=key:
                    self.prompt=model.create_voice_clone_prompt(ref_audio=str(ref),ref_text=ref_text)
                    self.prompt_key=key
                kwargs["voice_clone_prompt"]=self.prompt
            else:
                kwargs.update(ref_audio=str(ref),ref_text=ref_text)
            hook=None
            if self.key[2]=="cpu" and self.progress and hasattr(model,"register_forward_hook"):
                hook=model.register_forward_hook(lambda *_: self.progress())
            try:
                audio=model.generate(**kwargs)
            finally:
                if hook is not None:hook.remove()
        out=io.BytesIO()
        sf.write(out,audio[0],int(model.sampling_rate or 24000),format="WAV",subtype="PCM_16")
        wav=out.getvalue()
        if not wav or len(wav)>8*1024*1024:raise ValueError("生成音频为空或过大。")
        return {"wav":base64.b64encode(wav).decode("ascii")}
    def dispatch(self,msg):
        cfg=msg.get("config",{})
        op=msg.get("op")
        if op=="probe":return self.probe(cfg)
        if op=="warmup":
            family=msg["family"]
            if family not in ("OmniVoice","Qwen3-ASR"):raise ValueError("预热模型无效。")
            model=self.model_for(family,cfg)
            # Initialize GPU kernels silently. Never open the user's reference or microphone.
            warmed=False
            if family=="OmniVoice" and self.key[2]!="cpu":
                import torch
                import numpy as np
                rate=int(model.sampling_rate or 24000)
                silence=np.zeros((1,rate),dtype=np.float32)
                try:
                    with torch.inference_mode():
                        model.generate(text="你好。",ref_audio=(silence,rate),ref_text="测试。",
                                       num_step=2,preprocess_prompt=False,postprocess_output=False)
                    warmed=True
                except (TypeError,ValueError,AttributeError):
                    # Older implementations may require a file or voiced input.
                    pass
            return {"model":family,"device":self.key[2],"gpu_warmed":warmed}
        if op=="asr":return self.asr(cfg,msg["audio"])
        if op=="tts":return self.tts(cfg,msg["text"])
        raise ValueError("未知的本地语音请求。")

def main():
    # NumPy's small batched attention products should not start an extra
    # thread pool alongside PyTorch. This setting is local to the worker.
    os.environ["OPENBLAS_NUM_THREADS"]="1"
    protocol=sys.stdout
    # Libraries may emit logs to stdout. Keep our IPC channel JSON-only.
    sys.stdout=sys.stderr
    def progress():
        protocol.write('{"progress":"tts_step"}\n')
        protocol.flush()
    runtime=Runtime(progress)
    for line in sys.stdin:
        try:
            msg=json.loads(line);response={"ok":True,"result":runtime.dispatch(msg)}
        except Exception as e:
            runtime.release()
            response={"ok":False,"error":f"{type(e).__name__}: {str(e)[:550]}"}
        protocol.write(json.dumps(response,ensure_ascii=True)+"\n");protocol.flush()
    runtime.release()

if __name__=="__main__":main()
