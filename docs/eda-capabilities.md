# EDA 能力核实记录（v0.5.3 点击定位）

核实对象：本机嘉立创 EDA 专业版安装目录中的扩展 API 类型定义  
`C:\Program Files\lceda-pro\resources\app\assets\pro-api\0.3.101.420b48f4\api-types.d.ts`

## 已核实可用的只读/定位接口

- `eda.dmt_Project.getCurrentProjectInfo()`：返回工程树，`data[]` 为板子列表；每块板包含 `name`、`schematic.page[]`（图页 `name` / `uuid`）和 `pcb`（`name` / `uuid`）。
- `eda.dmt_EditorControl.openDocument(uuid)` / `activateDocument(tabId)` / `waitForDocumentReady(tabId, timeout)`：打开并等待图页或 PCB 文档就绪。
- `eda.sch_PrimitiveComponent.getAll(componentType?, allSchematicPages?)`、`getAllPrimitiveId(...)`、`get(primitiveIds)`
- `eda.sch_PrimitiveComponent` 图元对象：`getState_Designator()`、`getState_PrimitiveId()`
- `eda.pcb_PrimitiveComponent.getAll(layer?, primitiveLock?)`、`get(primitiveIds)`；PCB 图元对象同样提供 `getState_Designator()` / `getState_PrimitiveId()`
- `eda.sch_SelectControl.doSelectPrimitives(primitiveIds)` / `clearSelected()`
- `eda.pcb_SelectControl.doSelectPrimitives(primitiveIds)` / `clearSelected()`
- `eda.dmt_EditorControl.zoomToSelectedPrimitives(tabId?)`：缩放到已选中图元，返回视口边界或 `false`
- `eda.sch_SelectControl.doCrossProbeSelect(components, pins, nets, highlight, select)` / `pcb_SelectControl.doCrossProbeSelect(...)`：跨原理图/PCB 交叉探测；当前 v0.5.3 只使用同页选择 + 缩放，未自动触发跨编辑器探针。
- `eda.sch_PrimitiveComponent.modify(primitiveId, {otherProperty:{...}})`：用于已有功能的「写回分类」，仍只改器件自定义属性，不改位号/封装/连接。

## 关键限制（实现时已处理）

1. **`allSchematicPages=true` 不会主动加载未打开的图页**，只返回已加载页中的器件；因此定位时必须按工程树逐页 `openDocument` + `waitForDocumentReady` 后再 `getAll()`。
2. **多板/多页可能位号重名**（例如两块板都有 R1）；定位结果必须按 `板子 / 图页 / 位号 / 图元 ID` 去重并列出候选让用户选择，不能默认只取第一个。
3. `doSelectPrimitives` 的图元 ID 以字符串数组传入；PCB 侧对器件图元同样可用。若画布不支持缩放，`zoomToSelectedPrimitives` 返回 `false`，此时仍保留选中状态。
4. 单页读取失败不能中断整个工程查找；实现里逐页 `try/catch` 跳过异常页，最后统一报告未找到或列出已有候选。
5. 定位只做打开、选中、缩放，不修改任何 EDA 图元或 BOM 文件；页面保留「复制位号」按钮作为非 EDA 环境/接口受限时的兜底。