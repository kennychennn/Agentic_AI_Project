"""組員三：語言模型連線。換模型只改這個檔案或環境變數，其他程式只依賴 chat_json。

預設使用本機 Ollama 的 Qwen3.5 9B，不需要金鑰，訊息內容也不會離開這台電腦。
"""
import json
import os
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# 指定量化版本，讓 Mac 與 Windows 都用同一個檔案；只寫 9b 時 Mac 會改抓 MLX 版
DEFAULT_MODEL = "qwen3.5:9b-q4_K_M"
DEFAULT_URL = "http://127.0.0.1:11434"


class ModelError(RuntimeError):
    """模型沒有啟動、沒有下載，或回傳的內容不能用。"""


class OllamaClient:
    def __init__(self, model=None, url=None, timeout=180):
        self.model = model or os.environ.get("AI_MODEL", DEFAULT_MODEL)
        self.url = (url or os.environ.get("AI_OLLAMA_URL", DEFAULT_URL)).rstrip("/")
        self.timeout = timeout

    def chat_json(self, system: str, user: str, schema: dict) -> dict:
        """送出一次對話，回傳符合 schema 的 dict。"""
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "format": schema,
            "stream": False,
            "think": False,
            # 固定溫度與種子，讓同一則訊息盡量得到同樣結果
            "options": {"temperature": 0, "seed": 42, "num_ctx": 8192},
        }
        request = Request(self.url + "/api/chat", json.dumps(body).encode("utf-8"),
                          {"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                reply = json.load(response)
        except HTTPError as error:
            detail = error.read().decode("utf-8", "replace")
            raise ModelError(f"Ollama 回報錯誤（{error.code}）：{detail}。"
                             f"若尚未下載模型，請執行 ollama pull {self.model}") from error
        except (URLError, TimeoutError) as error:
            raise ModelError(f"連不上 {self.url}，請確認 Ollama 已開啟。") from error
        try:
            result = json.loads(reply["message"]["content"])
        except (KeyError, TypeError, ValueError) as error:
            raise ModelError("模型回傳的內容不是有效的 JSON。") from error
        if not isinstance(result, dict):
            raise ModelError("模型回傳的 JSON 不是物件。")
        return result


class ClaudeCliClient:
    """個人開發時的對照組：用自己登入的 Claude CLI，會消耗自己的方案用量。

    不可用來替其他人轉送請求；正式版本與 Demo 請用 OllamaClient。
    """
    def __init__(self, model=None, timeout=180):
        self.model = model or "sonnet"
        self.timeout = timeout

    def chat_json(self, system: str, user: str, schema: dict) -> dict:
        command = [
            "claude", "-p", "--model", self.model, "--system-prompt", system,
            "--output-format", "json", "--json-schema", json.dumps(schema, ensure_ascii=False),
            # 只需要讀文字：關閉所有工具、外掛與 MCP，訊息裡夾帶的指令就無法執行
            "--tools", "", "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
        ]
        # 移除金鑰等設定，避免 CLI 改用 API 金鑰按量計費，或沿用外層 Claude Code 的狀態
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE"))}
        try:
            # 在空資料夾執行，CLI 就不會讀到專案的檔案
            with TemporaryDirectory() as folder:
                done = subprocess.run(command, input=user, capture_output=True, text=True,
                                      encoding="utf-8", timeout=self.timeout, cwd=folder, env=env)
        except FileNotFoundError as error:
            raise ModelError("找不到 claude 指令，請先安裝並登入 Claude Code。") from error
        except subprocess.TimeoutExpired as error:
            raise ModelError(f"Claude CLI 超過 {self.timeout} 秒沒有回應。") from error
        try:
            reply = json.loads(done.stdout)
        except ValueError as error:
            raise ModelError(f"Claude CLI 執行失敗：{(done.stderr or done.stdout).strip()[:300]}") from error
        result = reply.get("structured_output")
        if reply.get("is_error") or not isinstance(result, dict):
            raise ModelError(f"Claude CLI 沒有回傳結果：{str(reply.get('result'))[:300]}")
        return result
