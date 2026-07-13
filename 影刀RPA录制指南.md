# 影刀 RPA 原子化录制指南 — Web 表单版

> 本文档与 `agent_commander.py` + `recruitment_platform.html` 配对使用。
> Agent 是大脑（发指令），影刀是手脚（在浏览器中执行填表+异常回传）。

---

## 一、通信协议

Agent 和影刀之间通过两个 JSON 文件通信，都在项目根目录下。

### Agent → 影刀：`rpa_instructions.json`

Agent 写好指令，影刀读取执行。现在是 **form_fill** 格式：

```json
{
  "decision_id": "dec_20260713102034",
  "timestamp": "2026-07-13T02:20:34Z",
  "decision": {
    "decision_type": "form_fill",
    "reasoning": "张三匹配Python岗位, 经验3年",
    "candidates_to_fill": [
      {
        "name": "张三",
        "source_file": "张三.pdf",
        "fill_plan": [
          {"field_name": "name",         "css_selector": "#field_name",         "value": "张三",           "action": "fill_input"},
          {"field_name": "phone",        "css_selector": "#field_phone",        "value": "13800138000",    "action": "fill_input"},
          {"field_name": "experience",   "css_selector": "#field_experience",   "value": "3-5年",          "action": "select_option"},
          {"field_name": "position",     "css_selector": "#field_position",     "value": "Python开发",      "action": "select_option"},
          {"field_name": "skills",       "css_selector": "#field_skills",       "value": "Python, Django",  "action": "fill_input"},
          {"field_name": "match_result", "css_selector": "#field_match_result", "value": "通过初筛",         "action": "select_option"},
          {"field_name": "notes",        "css_selector": "#field_notes",        "value": "Agent自动录入",    "action": "fill_textarea"}
        ]
      }
    ],
    "candidates_to_skip": [
      {"name": "李四", "reason": "技能不符：无Python技能"}
    ],
    "summary": {"total": 3, "to_fill": 1, "to_skip": 2, "to_review": 0}
  }
}
```

**action 类型对应表**：

| action | 含义 | 影刀组件 | 定位方式 |
|--------|------|---------|---------|
| `fill_input` | 填写文本输入框 | `填写文本` | `css_selector`（如 `#field_name`） |
| `select_option` | 选择下拉选项 | `选择下拉项` | `css_selector` + `value`（如选中 "3-5年"） |
| `fill_textarea` | 填写多行文本框 | `填写文本` | `css_selector`（如 `#field_notes`） |

### 影刀 → Agent：`rpa_feedback.json`

影刀执行出错时，把现场信息写入：

```json
{
  "feedback_type": "element_not_found",
  "task_id": "task_001",
  "failed_step": 3,
  "current_candidate": "张三",
  "field_attempted": "experience",
  "locator_tried": "#field_experience",
  "value_attempted": "3-5年",
  "page_snapshot": "<div class='form-group'>...</div>",
  "page_screenshot": "error_20260713_103000.png",
  "error_message": "元素未找到：css_selector=#field_experience"
}
```

### 轮询机制

影刀工作循环：
```
打开浏览器 → 导航到 recruitment_platform.html
    │
    ▼
读取 rpa_instructions.json → 有 form_fill 指令？
    │                        ↓ 是
    │                   遍历 candidates_to_fill:
    │                      │
    │                      ├─ 遍历该候选人的 fill_plan:
    │                      │     ├─ fill_input    → 定位输入框 → 填写文本
    │                      │     ├─ select_option → 定位下拉框 → 选择选项
    │                      │     └─ fill_textarea → 定位文本框 → 填写文本
    │                      │
    │                      ├─ 全部填完 → 点击 #btn_submit
    │                      │     ├─ 成功 → 检查是否有弹窗 → 处理 → 下一条
    │                      │     └─ 失败 → 异常处理流程
    │                      │
    │                      └─ 遇错:
    │                            ├─ 写 rpa_feedback.json
    │                            ├─ 等 Agent 响应（轮询）
    │                            └─ 重读 rpa_instructions.json → 重试
    │
    └─ 全部完成 → 等新指令
```

---

## 二、原子能力库

> 在影刀中录制这些"原子动作"，每个独立封装，接受参数。

---

### 能力 1：打开招聘平台页面

| 项目 | 内容 |
|------|------|
| 影刀动作 | `打开浏览器` → `导航到指定URL` |
| 输入参数 | URL = `"file:///" + $project_dir + "/recruitment_platform.html"` |
| 输出 | 浏览器窗口已打开，页面已加载 |
| 异常 | 页面加载超时 → 触发反馈流程 |

**录制要点：**
1. 用影刀的"打开浏览器"组件（Chrome/Edge 均可）
2. URL 注意格式：本地文件用 `file:///E:/project/resume-rpa-demo/recruitment_platform.html`
3. 页面加载后等待 2 秒确保 JS 初始化完成
4. 检查页面标题是否为 "招聘管理平台 v2.1"

---

### 能力 2：读取 JSON 指令文件

| 项目 | 内容 |
|------|------|
| 影刀动作 | `读取文件` → `JSON解析` |
| 输入参数 | `$project_dir + "\rpa_instructions.json"` |
| 输出 | 影刀变量 `$instruction`（解析后的 JSON 对象） |
| 异常 | 文件不存在或 JSON 解析失败 → 等待 3 秒重试 → 仍失败则退出 |

**录制要点：**
1. 影刀"读取文件"组件，路径用变量拼接
2. 用"JSON解析"组件解析
3. 如果 `decision_type` 不是 `form_fill` → 跳过，继续轮询
4. 如果 `candidates_to_fill` 为空 → 跳过，继续轮询

---

### 能力 3：填写文本输入框（fill_input）

| 项目 | 内容 |
|------|------|
| 影刀动作 | `等待元素出现` → `点击元素` → `填写文本` |
| 输入参数 | 定位器 `$css_selector`（如 `#field_name`） |
|  | 值 `$value`（如 "张三"） |
| 异常 | 元素不存在 / 元素不可交互 → 触发反馈流程 |

**录制要点：**
1. **先清空**：点击输入框 → Ctrl+A → 删除，确保不会追加到旧内容
2. 用 CSS 选择器定位（`#field_name`）
3. 如果 CSS 选择器找不到 → 回退尝试 XPath：`//input[@name='name']`
4. 填写后等待 0.3 秒
5. 影刀中设置变量 `$css_selector` 和 `$value` 从 fill_plan 的当前条目读取

---

### 能力 4：选择下拉选项（select_option）

| 项目 | 内容 |
|------|------|
| 影刀动作 | `等待元素出现` → `点击下拉框` → `点击选项` |
| 输入参数 | 下拉框定位器 `$css_selector`（如 `#field_experience`） |
|  | 选项文本 `$value`（如 "3-5年"） |
| 异常 | 选项不存在 → 触发反馈流程（Agent 需判断最接近的选项） |

**录制要点：**
1. 先点击下拉框展开
2. 用"包含文本"匹配选项（影刀的"选择下拉项"组件）
3. **关键**：如果选项文本匹配失败，不要跳过——截取下拉框的 HTML 发给 Agent
4. 选择后等待 0.3 秒

**常见失败场景**：管理面板改了选项文本（"通过初筛"→"AI初筛通过"），影刀找不到旧文本。此时需要把下拉框的 option 列表抓下来发给 Agent。

---

### 能力 5：填写多行文本框（fill_textarea）

| 项目 | 内容 |
|------|------|
| 影刀动作 | `等待元素出现` → `点击元素` → `填写文本` |
| 输入参数 | 定位器 `$css_selector`（如 `#field_notes`） |
|  | 值 `$value` |
| 异常 | 元素不存在 → 触发反馈流程 |

与能力 3 相同，区别是目标元素是 `<textarea>`。

---

### 能力 6：点击提交按钮

| 项目 | 内容 |
|------|------|
| 影刀动作 | `等待元素出现` → `点击元素` |
| 输入参数 | 定位器 `#btn_submit` |
| 异常 | 按钮不可点击 / 点击后出现弹窗 / 点击后页面报错 |

**录制要点：**
1. 点击后等待 1-2 秒
2. **检查是否弹出确认弹窗**（见能力 7）
3. **检查是否有表单验证错误**（见能力 8）
4. **检查候选人表格是否新增了一行**——这是成功的标志

---

### 能力 7：处理确认弹窗

| 项目 | 内容 |
|------|------|
| 影刀动作 | `等待元素出现` → `判断弹窗内容` → `点击确认或取消` |
| 输入参数 | 弹窗定位器 `#modal-confirm`（确认弹窗） |
|  | 确认按钮 `#btn-modal-confirm` |
|  | 取消按钮 `#btn-modal-cancel` |
| 异常 | 弹窗内容异常 → 截图 → 反馈 Agent |

**录制要点：**
1. 点击提交按钮后，等待 1 秒，检查 `#modal-confirm` 是否出现
2. 如果出现 → 点击 `#btn-modal-confirm` 确认提交
3. 如果弹窗内容是错误提示而非确认 → 截图 → 反馈 Agent
4. **注意**：确认弹窗不一定出现（取决于管理面板是否开启），所以要做条件判断

---

### 能力 8：检查表单验证错误

| 项目 | 内容 |
|------|------|
| 影刀动作 | `获取元素文本` → `判断是否包含错误信息` |
| 输入参数 | 错误信息区域（`.field-error` 或有 `has-error` 类的元素） |
| 输出 | 错误信息文本 |
| 异常 | — |

**录制要点：**
1. 点击提交按钮后，检查页面是否有 `.field-error` 显示
2. 如果有 → 提取错误文本 → 写入 feedback
3. 常见错误：必填字段为空、格式校验失败、新增的必填字段未填写

---

### 能力 9：截屏保存（全局异常用）

| 项目 | 内容 |
|------|------|
| 影刀动作 | `截屏` → `保存图片` |
| 输入参数 | 保存路径 `$project_dir + "\screenshots\" + $timestamp + ".png"` |
| 输出 | 截图文件路径字符串 |

**录制要点：**
1. 用影刀的"截取全屏"组件
2. 保存到 `screenshots/` 子目录（首次运行前需创建）
3. 文件名格式：`error_yyyyMMdd_HHmmss.png`

---

### 能力 10：抓取页面 HTML 片段

| 项目 | 内容 |
|------|------|
| 影刀动作 | `获取页面元素` → `获取 outerHTML` |
| 输入参数 | 出错元素的父容器（通常是表单区域 `#form-candidate-entry`） |
| 输出 | HTML 文本字符串（截取前 3000 字符，够 Agent 分析结构变化） |

**录制要点：**
1. 优先抓取整个表单的 HTML：定位 `#form-candidate-entry`
2. 如果是下拉框找不到选项，抓取该下拉框的 HTML（含所有 `<option>`）
3. 截取前 3000 字符即可，DeepSeek 处理能力有限

---

### 能力 11：检查 Agent 响应（轮询）

| 项目 | 内容 |
|------|------|
| 影刀动作 | `循环 + 读取文件 + 判断` |
| 逻辑 | 每隔 3 秒读取 `rpa_instructions.json` |
|  | 对比 `decision_id` 是否变化 |
|  | 变化 → Agent 给出了新指令 → 退出等待 |
|  | 最长等待 120 秒 → 超时则写错误日志并退出 |

---

### 能力 12：验证候选人已录入

| 项目 | 内容 |
|------|------|
| 影刀动作 | `获取元素文本` → `判断是否包含候选人姓名` |
| 输入参数 | 候选人姓名 `$candidate_name` |
| 输出 | 在候选人表格 `#candidate-tbody` 中是否能找到该姓名 |
| 异常 | 找不到 → 说明提交可能失败，触发反馈流程 |

---

## 三、全局异常处理规则

> 在影刀中配置一次，覆盖所有 12 个原子能力。

### 触发条件

配置为"流程中任意步骤执行失败时触发"。影刀内置的元素超时、操作失败都会触发。

### 异常处理流程

```
步骤失败
  │
  ├─ 1. 收集失败上下文
  │     - 当前处理的候选人姓名
  │     - 当前执行的 fill_plan 步骤（field_name + action + css_selector + value）
  │     - 失败类型（见下表）
  │
  ├─ 2. 截屏（调用能力 9）
  │
  ├─ 3. 抓取页面 HTML 片段（调用能力 10）
  │     - 如果是元素找不到 → 抓取包含该元素的父容器 HTML
  │     - 如果是下拉选项找不到 → 抓取整个下拉框的 option 列表
  │     - 如果是验证失败 → 抓取整个表单 + 错误提示
  │
  ├─ 4. 组装 feedback JSON
  │     {
  │       "feedback_type": "element_not_found",
  │       "task_id": "$current_task_id",
  │       "failed_step": $step_number,
  │       "current_candidate": "$candidate_name",
  │       "field_attempted": "$field_name",
  │       "locator_tried": "$css_selector",
  │       "value_attempted": "$value",
  │       "page_snapshot": "$html_snippet",
  │       "page_screenshot": "$screenshot_path",
  │       "error_message": "$error_details"
  │     }
  │
  ├─ 5. 写入 rpa_feedback.json
  │
  ├─ 6. 等待 Agent 响应（调用能力 11）
  │     - 轮询 rpa_instructions.json
  │     - decision_id 变化 = Agent 已响应
  │
  ├─ 7. 读取新指令
  │     - 如果 decision_type = "rpa_fix" → 按 actions 逐条执行
  │     - 每条 action 包含: step, new_action, new_selector, new_value, reasoning
  │
  └─ 8. 从失败的步骤重试
        - 用修正后的 selector + value 重新执行
        - 成功 → 继续后续步骤
        - 再次失败 → 再次触发异常处理（回到步骤 1）
```

### 错误类型映射表

| 影刀实际发生的情况 | feedback_type 值 | Agent 会怎么做 |
|-------------------|-----------------|---------------|
| CSS 选择器找不到元素 | `element_not_found` | 从 HTML 片段找新选择器 |
| 下拉选项中找不到指定文本 | `option_not_found` | 分析 option 列表，选最接近的 |
| 提交后出现确认弹窗 | `unexpected_modal` | 判断弹窗类型，给处理方案 |
| 提交后表单验证失败 | `validation_error` | 分析缺少哪个字段，补填值 |
| 提交后表格没有新记录 | `submit_failed` | 分析可能原因，给出修正 |
| 页面加载超时 | `page_timeout` | 判断是否需要刷新重试 |
| 输入框不可编辑 | `element_not_interactable` | 分析原因，可能需先点击其他元素 |
| 新出现的必填字段 | `missing_required_field` | 从 HTML 识别新字段，补填值 |

---

## 四、主流程录制

### 场景：候选人智能录入

```
┌──────────────────────────────────────────────────┐
│         主流程：招聘平台候选人录入                  │
└──────────────────────────────────────────────────┘

初始化:
  1. 设置变量 $project_dir = "E:\project\resume-rpa-demo"
  2. 设置变量 $poll_interval = 3 (秒)
  3. 设置变量 $max_wait = 120 (秒)
  4. 设置变量 $last_decision_id = ""

主循环:
  │
  ├─ [步骤1] 打开招聘平台页面（能力1）
  │     └─ 失败 → 等待重试 → 仍失败则退出
  │
  ├─ [步骤2] 读取 rpa_instructions.json（能力2）
  │     └─ 如果无指令或 decision_id 未变化 → 等待 3 秒 → 重新读取
  │
  ├─ [步骤3] 检查 decision_type：
  │     ├─ "form_fill" → 继续执行录入流程
  │     └─ 其他类型 → 跳过，回到步骤2
  │
  ├─ [步骤4] 切换到"录入候选人"Tab
  │     └─ 点击侧边栏 "录入候选人" 或直接操作 Tab
  │         （可选：表单页面是默认可见的，切换确保在正确页面）
  │
  ├─ [步骤5] 遍历 candidates_to_fill，对每个候选人:
  │     │
  │     ├─ 遍历该候选人的 fill_plan，逐条执行:
  │     │   ├─ action = "fill_input"    → 调用能力3
  │     │   ├─ action = "select_option" → 调用能力4
  │     │   └─ action = "fill_textarea" → 调用能力5
  │     │
  │     ├─ 全部填完 → 点击 #btn_submit（能力6）
  │     │
  │     ├─ 检查是否弹出确认弹窗（能力7）
  │     │   └─ 有弹窗 → 点击确认
  │     │
  │     ├─ 检查是否有验证错误（能力8）
  │     │   └─ 有错误 → 异常处理流程
  │     │
  │     ├─ 验证录入成功（能力12）
  │     │   └─ 在候选人表格中找到该候选人姓名
  │     │
  │     └─ 清空表单 → 处理下一个候选人
  │
  ├─ [步骤6] 记录 candidates_to_skip（跳过不录入的）
  │
  └─ [步骤7] 完成
        └─ 输出统计: 成功录入X人, 跳过X人, 待确认X人
```

### 影刀录制时的关键点

1. **CSS 选择器优先**：Agent 指令中的 `css_selector`（如 `#field_name`）是首选定位方式
2. **回退到 XPath**：如果 CSS 选择器失败，尝试 `//input[@name='name']`
3. **每条 fill_plan 独立异常**：不是整批失败才反馈——单条失败就触发
4. **主流程不要写 try-catch**：让异常冒泡到全局规则
5. **处理完一个候选人才清空表单**：不要在填到一半时清空

---

## 五、第一次配置 Checklist

按顺序完成：

- [ ] **1. 环境准备**
  - [ ] 确认 `recruitment_platform.html` 在浏览器中能正常打开
  - [ ] 确认 `agent_commander.py` 能正常运行（`python agent_commander.py`）
  - [ ] 确认 `resume_data.json` 有提取好的简历数据
  - [ ] 创建 `screenshots/` 子目录

- [ ] **2. 项目变量**
  - [ ] 在影刀中设置全局变量 `$project_dir = "E:\project\resume-rpa-demo"`
  - [ ] 设置 `$last_decision_id = ""`

- [ ] **3. 原子能力录制**（逐个录制，每个独立测试）
  - [ ] 能力 1：打开浏览器 → 导航到本地 HTML
  - [ ] 能力 2：读取并解析 JSON 文件
  - [ ] 能力 3：填写文本输入框（fill_input）
  - [ ] 能力 4：选择下拉选项（select_option）
  - [ ] 能力 5：填写多行文本（fill_textarea）
  - [ ] 能力 6：点击提交按钮
  - [ ] 能力 7：处理确认弹窗（条件判断 + 点击确认）
  - [ ] 能力 8：检查表单验证错误
  - [ ] 能力 9：截屏保存
  - [ ] 能力 10：抓取页面 HTML 片段
  - [ ] 能力 11：轮询检查 Agent 响应
  - [ ] 能力 12：验证候选人已录入

- [ ] **4. 全局异常处理规则**：按第三节配置

- [ ] **5. 主流程录制**：按第四节串联所有原子能力

- [ ] **6. 端到端测试 — 正常流程**
  - [ ] 6.1 启动 `agent_commander.py`（监控模式）
  - [ ] 6.2 浏览器打开 `recruitment_platform.html`
  - [ ] 6.3 写入指令：`echo "录入匹配Python岗位的候选人" > command.txt`
  - [ ] 6.4 影刀读取指令 → 执行填表 → 验证候选人出现在表格中

- [ ] **7. 异常测试 — 反馈回路**
  - [ ] 7.1 在管理面板打开"重命名字段"→ 影刀执行 → 检查 feedback 是否生成
  - [ ] 7.2 在管理面板打开"修改下拉选项"→ 影刀执行 → Agent 是否给出新选项
  - [ ] 7.3 在管理面板打开"启用确认弹窗"→ 影刀执行 → 是否正确处理弹窗
  - [ ] 7.4 在管理面板打开"添加学历字段"→ 影刀执行 → Agent 是否识别并补填

---

## 六、与 Agent 的协作时序（完整回路）

```
  Agent (agent_commander.py)              RPA (影刀)                  招聘平台 (HTML)
 ══════════════════════════════           ═══════════                ══════════════
                                         │
  进入监控模式                             │
  等待指令或反馈...                        │
                                         │ 打开浏览器
                                         │ 导航到 recruitment_platform.html ──→ 页面加载完成
                                         │
                                         │ 读取 rpa_instructions.json
                                         │ (首次可能为空或无 form_fill)
                                         │
  ※ 人写入 command.txt:                  │
    "录入匹配Python岗位的候选人"            │
                                         │
  Agent 分析:                            │
  → 读取 resume_data.json                │
  → 读取表单结构                           │
  → DeepSeek 决策                        │
  → 写 rpa_instructions.json             │
     (decision_type: form_fill)          │
                                         │
                                         │ 轮询发现新指令
                                         │ decision_type = form_fill
                                         │
                                         │ 遍历 candidates_to_fill:
                                         │
                                         │ ── 张三: fill_input #field_name "张三" ──→ ✅
                                         │ ── 张三: fill_input #field_phone "138..." ──→ ✅
                                         │ ── 张三: select_option #field_experience ──→ ✅
                                         │ ... (全部填完)
                                         │ ── 点击 #btn_submit ──────────────────────→ 提交成功
                                         │ ── 检查候选人表格 ─────────────────────────→ 张三已出现
                                         │
                                         │ ✅ 张三录入完成
                                         │
                                         │ ── 李四: 在 candidates_to_skip 中 → 跳过
                                         │ ── 王五: 在 candidates_to_skip 中 → 跳过
                                         │
                                         │ 完成。等待新指令。

  ════════ 异常场景 ════════               │
                                         │
  ※ 管理面板开启了"重命名字段"             │
                                         │
                                         │ 轮询到新指令，开始执行
                                         │ ── select_option #field_experience "3-5年" ──→ ❌ 元素未找到!
                                         │
                                         │ 全局异常触发:
                                         │ 1. 截屏
                                         │ 2. 抓取表单 HTML 片段
                                         │    → 发现字段已改名为 "work_experience"
                                         │ 3. 写 rpa_feedback.json
                                         │
  Agent 检测到 feedback                   │
  → 分析 HTML 片段                       │
  → 发现 name 从 experience 变为          │
      work_experience                   │
  → 写 rpa_fix 指令:                     │
    new_selector: "#field_experience"    │
    (或 XPath: //select[@name='work_experience'])
                                         │
                                         │ 轮询发现 rpa_fix
                                         │ 用新 selector 重试
                                         │ ── select_option #field_experience ──→ ✅
                                         │ 继续后续步骤...
                                         ═
```

---

## 七、管理面板异常场景速查

打开 `recruitment_platform.html` → 右上角 ⚙ 管理面板，有 4 个开关可随时切换：

| 开关 | 模拟的场景 | 影刀会遇到什么 | Agent 如何修复 |
|------|-----------|---------------|---------------|
| 🔄 重命名字段 | 平台管理员改了字段名 | `#field_experience` 的 `name` 属性从 `experience` 变为 `work_experience`，影刀用旧 XPath 找不到 | 从 HTML 片段中发现新 name，改用 `//select[@name='work_experience']` |
| 🔄 修改下拉选项 | 平台更新了筛选流程 | "通过初筛"选项消失，变成"AI初筛通过"/"AI初筛未通过" | 分析 option 列表，将 "通过初筛" 映射到 "AI初筛通过" |
| 🔄 启用确认弹窗 | 平台新增二次确认 | 点击提交后弹出 `#modal-confirm` | 识别弹窗，给出"点击 #btn-modal-confirm"指令 |
| 🔄 添加学历字段 | HR 要求新增必填信息 | 表单验证失败，缺少"学历"字段 | 从 HTML 片段识别新字段 `#field_degree`，补填合适的值 |

**测试建议**：每次只开一个开关，验证完整回路后再关掉，换下一个。不要同时开所有开关。

---

## 八、快速调试命令

```bash
# Agent 端

# 查看表单结构
python agent_commander.py --form

# 单次指令测试
python agent_commander.py -c "录入匹配Python岗位的候选人"

# 监控模式
python agent_commander.py

# 手动模拟 RPA 反馈
echo '{"feedback_type":"element_not_found","failed_step":3,"locator_tried":"#field_experience","page_snapshot":"<select name=\"work_experience\">...","current_candidate":"张三"}' > rpa_feedback.json

# 查看最新指令
cat rpa_instructions.json
```
