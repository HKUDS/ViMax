> 本文译自 ViMax 仓库的 `web/README.md`（HKUDS/ViMax，MIT 许可）。原文：https://github.com/HKUDS/ViMax

# ViMax Web

Web 工作区复用现有的 ViMax Agent 循环和 JSONL 事件流。它不在浏览器里实现工作流决策。

在 `ViMax` 仓库根目录，创建一次私有本地 Agent 配置：

```bash
cp configs/agent.example.yaml configs/agent.local.yaml
```

```bash
cd web
npm install
npm run dev
```

或者在仓库根目录执行：

```bash
./vimax web
```

默认地址是 `http://127.0.0.1:4173`。可以用 `VIMAX_WEB_HOST` 和 `VIMAX_WEB_PORT` 覆盖。

生产模式：

```bash
cd web
npm run build
cd ..
./vimax web start
```

Agent 的凭据仍然来自 ViMax 环境变量或 `configs/agent.local.yaml`。
