import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 需要清空的模型配置项：主用与备选两家。
AI_ENV_KEYS = (
    "EASYBOM_AI_BASE_URL", "EASYBOM_AI_API_KEY", "EASYBOM_AI_MODEL",
    "EASYBOM_AI_THINKING", "EASYBOM_AI_PROVIDER",
    "EASYBOM_AI_BACKUP_BASE_URL", "EASYBOM_AI_BACKUP_API_KEY", "EASYBOM_AI_BACKUP_MODEL",
    "EASYBOM_AI_BACKUP_THINKING", "EASYBOM_AI_BACKUP_PROVIDER",
)


@pytest.fixture(autouse=True)
def offline_ai_by_default(monkeypatch):
    """默认让所有用例走离线规则摘要。

    `easybom.ai` 导入时会读取项目根 `.env`，开发者本机若有真实密钥，
    报告类用例会真的调用付费接口：既产生费用，又因模型输出长度、是否输出
    表格而变化，导致断言时好时坏。需要验证模型的用例自行 setenv 覆盖即可。
    """
    for key in AI_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)