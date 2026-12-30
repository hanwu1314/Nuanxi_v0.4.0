"""Local ComfyUI speech recognition. No remote fallback or API key."""
import copy
import json
import time
import urllib.request
import urllib.error
import uuid
from pathlib import Path
from urllib.parse import urlsplit, quote

DEFAULT_URL = "http://127.0.0.1:8188/"
DEFAULT_MODELS = ""
MODEL_NODE = "AILab_Qwen3ASR"
SUPPORTED = {"LoadAudio", "PreviewAny", "ShowText|pysssss", MODEL_NODE,
             "Qwen3ASRLoader", "Qwen3ASRTranscribe", "Qwen3ASRTranscriber"}
PREVIEWS = {"PreviewAny", "ShowText|pysssss"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def normalize_url(url):
    p = urlsplit(url.strip())
    if (p.scheme != "http" or p.hostname not in {"127.0.0.1", "localhost", "::1"}
            or p.username or p.password or p.query or p.fragment or p.path not in {"", "/"}):
        raise ValueError("ComfyUI 地址必须是本机 HTTP（如 http://127.0.0.1:8188/）。")
    host = "[::1]" if p.hostname == "::1" else "127.0.0.1"
    return "http://" + host + ":" + str(p.port or 8188)


def load_workflow(path):
    try:
        f = Path(path)
        if f.stat().st_size > 2_000_000:
            raise ValueError("工作流文件过大。")
        graph = json.loads(f.read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise ValueError("无法读取本地 API 工作流。") from e
    if isinstance(graph, dict) and "prompt" in graph:
        graph = graph["prompt"]
    if not isinstance(graph, dict) or not graph or not all(
        isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("inputs"), dict)
        and isinstance(v.get("class_type"), str) for k, v in graph.items()
    ):
        raise ValueError("请选择 ComfyUI 导出的 API 格式 JSON，而不是普通工作流 JSON。")
    return graph


def local_model(root, options):
    if not root:
        raise ValueError("请先选择本机 Qwen3-ASR 模型目录。")
    p = Path(root)
    if not p.is_dir():
        raise ValueError("本地模型目录不存在，请检查模型路径。")
    # Only inspect the supplied model directory and its immediate subdirectories.
    dirs = [p] + [x for x in p.iterdir() if x.is_dir()]
    variants = []
    for d in dirs:
        if not (d / "config.json").is_file() or not any(d.glob("*.safetensors")):
            continue
        label = d.name.lower()
        try:
            config = json.loads((d / "config.json").read_text(encoding="utf-8"))
            label += " " + str(config.get("_name_or_path", "")).lower()
        except (OSError, ValueError):
            pass
        for size in ("0.6b", "1.7b"):
            if size in label:
                variants.extend((size, opt) for opt in options if isinstance(opt, str) and size in opt.lower())
    if not variants:
        raise ValueError("无法确认本地模型型号。请导出已经运行成功的 Qwen3-ASR API 工作流，避免自动下载模型。")
    return sorted(variants)[0][1]


def graph_nodes(graph):
    unsupported = [n["class_type"] for n in graph.values() if n["class_type"] not in SUPPORTED]
    if unsupported:
        raise ValueError("工作流含不支持的节点：" + "、".join(sorted(set(unsupported))) + "。请使用纯 ASR 工作流。")
    audio = [k for k, n in graph.items() if n["class_type"] == "LoadAudio"]
    preview = [k for k, n in graph.items() if n["class_type"] in PREVIEWS]
    asrs = [k for k, n in graph.items() if n["class_type"] in SUPPORTED - PREVIEWS - {"LoadAudio", "Qwen3ASRLoader"}]
    if len(audio) != 1 or len(preview) != 1 or len(asrs) != 1:
        raise ValueError("工作流必须只有一个 LoadAudio、一个 ASR 转写器和一个文本预览输出。")
    if len(graph) not in (3, 4):
        raise ValueError("请选择只包含音频输入、ASR 和文本预览的工作流。")
    # Verify that the chosen preview actually reads the ASR result and the ASR reads the uploaded audio.
    def links(node):
        return [v[0] for v in graph[node]["inputs"].values() if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int)]
    if asrs[0] not in links(preview[0]) or audio[0] not in links(asrs[0]):
        raise ValueError("请将 LoadAudio 接至 Qwen3-ASR，再将识别文本接至文本预览。")
    for k, n in graph.items():
        if n["class_type"] == MODEL_NODE:
            n["inputs"]["unload_models"] = True
    return audio[0], preview[0]


class ComfyASR:
    def __init__(self, url=DEFAULT_URL, model_dir=DEFAULT_MODELS, workflow="", timeout=180):
        self.url = normalize_url(url)
        self.model_dir = model_dir
        self.workflow = workflow
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def _json(self, path, data=None, content_type="application/json", timeout=15):
        if isinstance(data, dict):
            data = json.dumps(data).encode("utf-8")
        req = urllib.request.Request(self.url + path, data=data,
                                     headers={"Content-Type": content_type} if data is not None else {})
        try:
            with self.opener.open(req, timeout=timeout) as response:
                raw = response.read(32 * 1024 * 1024 + 1)
                if len(raw) > 32 * 1024 * 1024:
                    raise ValueError("ComfyUI 返回数据过大。")
                return json.loads(raw)
        except (OSError, ValueError) as e:
            raise ValueError("本地 ComfyUI 请求失败（" + path + "）：请检查 8188 服务、节点和控制台。" ) from e

    def object_info(self):
        return self._json("/object_info")

    def detect(self):
        info = self.object_info()
        nodes = sorted(k for k in info if "asr" in k.lower() and "qwen" in k.lower())
        if not nodes:
            return "ComfyUI 已连接，但未检测到 Qwen ASR 节点。"
        msg = "已检测到：" + "、".join(nodes)
        try:
            graph, _, _ = self.prepare(info)
            msg += "；API 工作流已就绪"
            model = next((n["inputs"].get("model") for n in graph.values() if n["class_type"] == MODEL_NODE), None)
            if model:
                msg += "；" + str(model) + "；识别后卸载"
        except ValueError as e:
            msg += "；" + str(e)
        return msg

    def prepare(self, info=None):
        info = self.object_info() if info is None else info
        if self.workflow:
            graph = copy.deepcopy(load_workflow(self.workflow))
        else:
            if MODEL_NODE not in info:
                raise ValueError("非自动适配的 Qwen ASR 插件，请选择已运行成功并导出的 API 工作流。")
            if "PreviewAny" not in info:
                raise ValueError("当前 ComfyUI 无 PreviewAny 节点，请导出已有文本预览的 API 工作流。")
            schema = info[MODEL_NODE]["input"]
            fields = {**schema.get("required", {}), **schema.get("optional", {})}
            choices = fields.get("model", [None])[0]
            if not isinstance(choices, list) or "unload_models" not in fields:
                raise ValueError("该节点版本不同，请选择 API 工作流。")
            model = local_model(self.model_dir, choices)
            inputs = {"audio": ["1", 0], "model": model, "unload_models": True}
            for key in ("precision", "language", "hints", "normalize_text"):
                spec = fields.get(key, [])
                if len(spec) > 1 and isinstance(spec[1], dict) and "default" in spec[1]:
                    inputs[key] = spec[1]["default"]
            if "precision" in fields and "fp16" in fields["precision"][0]:
                inputs["precision"] = "fp16"
            graph = {"1": {"class_type": "LoadAudio", "inputs": {"audio": ""}},
                     "2": {"class_type": MODEL_NODE, "inputs": inputs},
                     "3": {"class_type": "PreviewAny", "inputs": {"source": ["2", 0]}}}
        audio, preview = graph_nodes(graph)
        missing = [n["class_type"] for n in graph.values() if n["class_type"] not in info]
        if missing:
            raise ValueError("ComfyUI 缺少节点：" + "、".join(missing))
        return graph, audio, preview

    def upload(self, wav):
        boundary = "WhaleBuddy" + uuid.uuid4().hex
        def part(key, value):
            return ("--" + boundary + "\r\nContent-Disposition: form-data; name=\"" + key +
                    "\"\r\n\r\n" + value + "\r\n").encode()
        data = (part("type", "input") + part("subfolder", "WhaleBuddy_ASR") + part("overwrite", "true")
                + ("--" + boundary + "\r\nContent-Disposition: form-data; name=\"image\"; filename=\"recording.wav\"\r\n"
                   "Content-Type: audio/wav\r\n\r\n").encode() + wav
                + ("\r\n--" + boundary + "--\r\n").encode())
        result = self._json("/upload/image", data, "multipart/form-data; boundary=" + boundary)
        if result.get("name") != "recording.wav" or result.get("subfolder") != "WhaleBuddy_ASR" or result.get("type") != "input":
            raise ValueError("ComfyUI 返回了意外的音频路径。")
        return "WhaleBuddy_ASR/recording.wav"

    def transcribe(self, wav):
        graph, audio, preview = self.prepare()
        # Avoid submitting a new recording while another job is pending or running.
        queue = self._json("/queue")
        if queue.get("queue_running") or queue.get("queue_pending"):
            raise ValueError("ComfyUI 正在执行其他任务，请等待空闲后再说话。未上传录音。")
        graph[audio]["inputs"]["audio"] = self.upload(wav)
        # Distinct prompt id and cache key via nonce in client id; LoadAudio hashes bytes.
        result = self._json("/prompt", {"prompt": graph, "client_id": uuid.uuid4().hex})
        pid = result.get("prompt_id")
        if not isinstance(pid, str) or not pid:
            raise ValueError("ComfyUI 未接受 ASR 工作流，请检查节点设置。")
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            history = self._json("/history/" + quote(pid, safe=""))
            if pid in history:
                record = history[pid]
                if record.get("status", {}).get("status_str") == "error":
                    raise ValueError("本地 ASR 推理失败，请查看 ComfyUI 控制台（不会改用云端识别）。")
                output = record.get("outputs", {}).get(preview, {})
                text = output.get("text", [])
                if isinstance(text, str):
                    return text.strip()
                if isinstance(text, list) and all(isinstance(t, str) for t in text):
                    return "\n".join(text).strip()
                raise ValueError("本地 ASR 未返回文本，请检查文本预览节点。")
            time.sleep(.5)
        raise ValueError("本地 ASR 等待超时，请查看 ComfyUI；未切换云端识别。")
