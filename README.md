# 中国新能源汽车导购专家

从旧仓库 `leapmotor-car-expert` 来的用户，请先看[零跑专项版迁移说明](MIGRATION.md)。

**[v0.7.540 公开迭代版](https://github.com/EnderZhou/china-nev-guide/releases/tag/v0.7.540)** · [选择安装包](#下载与使用) · [查看实测进度](tests/client-test-all-models.md)

本版仍在进行 WorkBuddy 双入口验收。GitHub 的 Latest 表示最新公开下载版本。

面向中国大陆在售新能源汽车的独立导购专家与技能。每次查询重新核对相关车企官网。跨品牌资料按销量榜推进，见[车型资料建设](source/china-nev-guide/references/market-coverage.md)。

## 各平台入口

- WorkBuddy 专家 · [中国新能源汽车导购专家](https://www.workbuddy.cn/share/asset?shareCode=9BDN3cujNoeP0UlyAEOWNj&sig=ogEZTLcZdGYi-w0P)
- 技能平台 · [SkillHub](https://skillhub.cn/skills/indiv-enderzhou/china-nev-guide) · [ClawHub](https://clawhub.ai/enderzhou/china-nev-guide) · [魔搭 ModelScope](https://www.modelscope.cn/skills/zptxwd/china-nev-guide) · [技能派](https://skillpie.cn/skills?skill=china-nev-guide) · [虾评（试用版）](https://xiaping.coze.com/skill/817127bc-b909-4971-b64c-a1956d338539)

## 按需查证与迭代

普通购车问题从[技能入口](source/china-nev-guide/SKILL.md)按车型和问题查资料。定位脚本只返回线索，逐次对照所问车企的官方页面。当前回归表跟踪比亚迪 12 个公开商品。另按[官网目录与月榜审计](tests/market-audit-2026-11.json)排查未登记商品和版型，区分厂家列价、起价、缺货信号与实际接单。

维护者从[长期目标提示词](docs/long-term-goal.md)、[迭代指南](docs/iteration.md)和[本批回归清单](tests/iteration.json)开始。按销量排查缺口、比对来源、按原题复验两个入口。使用一次候选构建验证同一批改动。

还款表缺项时，可用 `python -X utf8 scripts/quote_compare.py --check-installments 18 16 31965.78 32000.80` 做初步核对。四个示例数字依次是合同正常还款期数、已列正常还款笔数、已列还款总额和净放款，金额单位为元。另付尾款计入已列金额，笔数不并入正常期数。缺少输入时先核实，不自行补零。完整比较见[报价对账](source/china-nev-guide/references/quote-comparison.md)。

## 下载与使用

v0.7.540 仍处于候选阶段。大通 G50 混动可按用户点名的版型比较，逐项列出标配、可选布局与核载总数，价格单位待核时保留布局。比亚迪按相同预算逐行列出基础款与含选装款的余缺，保留“元起”。海狮 06 纯电参数表需要系统安装 Chrome、Edge 或 Chromium 才能渲染。尚未通过稳定版验收。

当前版本的客户端用例、已验证结果和待核事项见[全车型客户端验收](tests/client-test-all-models.md)。

| 安装目标 | 文件 |
|---|---|
| 标准 Agent Skill | [下载技能 ZIP](packages/v0.7.540/china-nev-guide.zip) |
| WorkBuddy 技能 | [下载技能格式 ZIP](packages/v0.7.540/china-nev-guide-workbuddy-skill.zip) |
| WorkBuddy 单专家 | [下载含提示词、资料和头像的专家 ZIP](packages/v0.7.540/china-nev-guide-workbuddy.zip) |

在 WorkBuddy 的“我的专家”中搜索“中国新能源汽车导购专家”。技能标识为 `china-nev-guide`，WorkBuddy 专家标识为 `china-nev-guide-workbuddy`。如已安装早期零跑专项版，本包会以独立条目显示。所有发行包可按 [SHA256SUMS.txt](SHA256SUMS.txt) 核验。

[全系购车目录](source/china-nev-guide/references/official-buying-catalog.md) · [逐版参数与选配](source/china-nev-guide/references/official-trim-specs.md) · [纯电补充参数](source/china-nev-guide/references/official-ev-specs.md) · [逐版选配价格](source/china-nev-guide/references/official-order-matrix.md) · [官方权益与金融](source/china-nev-guide/references/official-offer-terms.md)。

[多座查询脚本](scripts/family_seats.py)位于仓库根目录的 `scripts` 下，安装后位于技能目录的 `scripts` 下。可运行 `python -X utf8 scripts/family_seats.py --budget 140000 --min-seats 6` 查询五菱和江淮部分在售目录与配置表。只要六座可改用 `--seats 6`。只比较指定版型时，在各自查询命令末尾按每款追加一次 `--only "车系" "版型全名"`。同名客车保留各列，未匹配时按返回的序号复核。金额单位为元，结果不代表市场全部车型或当地成交价。缺少原文或单个厂家访问失败时，保留能独立核实的结果并标注缺口。

仓库可用 `python -X utf8 scripts/catalog_budget.py 250000 --seats 7 --powertrain 增程` 复算[包内历史目录的预算初筛](source/china-nev-guide/references/catalog-budget-examples.md)。目录只覆盖已有快照中的版型。跨品牌选车或查询目录外车型时，先按本轮车企官网证据逐版取数，再用 `scripts/screen_verified_trims.py` 复算；目录未命中只说明快照缺少符合条件的记录。若减免资格尚待确认，可分别用 `--tax half_2026_2027` 和 `--tax full` 比较两种情景。已知预计开票日时，可加 `--invoice-date 2027-01-01` 检查减半假设的适用日期。

[现金与分期对账](source/china-nev-guide/references/quote-comparison.md)可用 `python -X utf8 scripts/quote_compare.py tests/quote-comparison-example.json` 复算。[11 月配置器权益明细](source/china-nev-guide/references/november-configurator-offers.md)已核对九个版型，报价比较与新版权益解释尚待客户端复测。

报价 JSON 的每笔付款或补贴可填 `id`。同一报价内，同一流水只列一次。补贴到账后把原条目的类别改为 `received_rebate`，保留该流水编号。未知金额列入 `unquoted`。

如有按月等间隔的完整还款表，可在报价 JSON 根层加 `loan_rate_estimate`，其中 `net_proceeds` 为实际贷款本金扣除放款日直接贷款费用，`monthly_payments` 为从第一个月起逐月列出的贷款付款数组，末月另付尾款应计入当月。工具按这组贷款现金流估算复利年化。遇到首期或各期不等间隔时，可改填 `disbursement_date`（YYYY-MM-DD）和 `dated_payments`（每项包含 `date` 与 `amount`），按实际天数和每年 365 天估算。两种还款表选其一。

## 能回答什么

- 跨品牌按当期官网查证。历史零跑资料另收录 12 个车系的指导价目录，按对应车型页核对配置、座位、套装、选装试算和订购状态。C10、C11、C16 的 17 个版型另有逐字段配置库。
- 算差价：贵一万元买到哪些具体配置、五座六座差在哪、增程比纯电贵多少。
- **算购车支出**。2026—2027 年符合目录条件的新能源乘用车，按开票日期和含税价估算购置税，减税额上限为每辆 1.5 万元。分期按实际付款日分别汇总此前已付、提车当天尚需、提车后还需。对贷款方的累计付款按收款人另算，已到账补贴另列净自付。
- **按预算筛候选**：先问裸车还是落地、是否硬上限；超预算的车型只作标注差额的备选，不当合格推荐。**不把你的体验描述（"辅助驾驶好一点""空间大"）直接换成硬件或车系条件**——先问场景，确认后才加过滤，并说明因此去掉了哪几款。
- **判断补能是否可行**：家充四道门（车位／物业／电力／施工）、公共桩时间成本、长途补能估算。
- 解释辅助驾驶：硬件有什么、官方说支持什么、是否已交付——三层分开，不混为一谈。
- **讲质保与服务**（v0.5.0 新增，v0.5.1 修正）：基础质保（整车 4 年/12 万、三电 8 年/15 万，非营运与营运分开）与"终身质保权益"（限首任车主、限非营运、按批次公告发放）**分别核实**；C11 告知书先讲"未标版本与生效日期、元数据 2022-10"再给数值；首保、救援、代步车上限带车型给；权益期限拆成"现在还能不能领／已领到的还有效吗／持续享有什么条件"三问。C10、C16 条款文本本次未找到，会直说是缺口。
- 给试驾与订车清单：家庭成员实车验证、座椅与行李、同版本辅助驾驶试驾、合同与验车核对。
- 资料不足直说“未确认”，来源冲突并列展示并注明冲突类型。

## 主要资料文件

| 想知道什么 | 查哪个 |
|---|---|
| 版本参数 | [trim-comparison.md](source/china-nev-guide/references/trim-comparison.md)（由事实记录生成） |
| 差价与配置增量 | [trim-deltas.md](source/china-nev-guide/references/trim-deltas.md) |
| 辅助驾驶可用性 | [adas-matrix.md](source/china-nev-guide/references/adas-matrix.md) |
| 落地成本与购置税 | [purchase-cost.md](source/china-nev-guide/references/purchase-cost.md) |
| 家充与续航 | [charging-and-range.md](source/china-nev-guide/references/charging-and-range.md) |
| 家庭适配与试驾 | [family-test-drive.md](source/china-nev-guide/references/family-test-drive.md) |
| 质保、首保与救援、服务网点、流量与软件、订车交付 | [ownership-and-order.md](source/china-nev-guide/references/ownership-and-order.md) |
| 新手选车入口 | [buyer-intake.md](source/china-nev-guide/references/buyer-intake.md) |

## 数据来源与口径

17 个版本的价格按**来源级别**标注：

- **L1（15 个版本）**：历史核对中零跑中国官方车型页可复现，且配置库数值一致（C10 4 版、C11 纯电 3 版、C16 8 版）。
- **L1\*（2 个版本）**：C11 增程两款。官方页读到过这两档价格，但另一人独立复核时只重现纯电三档。**原因是未确认的**，可能涉及缓存或 CDN、页面版本、请求参数、前端渲染方式，也可能其中一次提取不完整；现有材料没有响应体或截图，不足以定位原因。这两档只有易车通用入口的间接同值登记，缺少独立佐证，保留 L1\*，**不能表述为“17 个版本均由官方双向核对”**。

级别只作用于价格。电池、芯片、续航等字段各有独立状态，不能继承价格的级别。

`sources.json` 共 **46 条**来源（去重后 45 个 URL），每条标 `read_status`（full-text 5／partial 40／blocked 1）与 `evidence_max`，并用 `covers{trims,fields,unsupported}` 声明适用范围，越界引用由程序拦截。**来源条数不等于独立证据数**：只有 5 条读到了可逐字引用的正文。

逐字段的事实记录在 `references/fact-records.json`（**261 条**，17 个版本），同时区分 `status`（值有多确定）与 `evidence`（材料多直接）；`confirmed` 但证据为 `indirect` 的有 43 条，如实标注不调高。配置矩阵与税表是它的派生视图，`check` 会拒绝过期视图。官方页面采集元数据与差异说明见 [证据文件](docs/evidence/2026-11-11-官方页面采集摘录.md)。

已知未确认字段与来源冲突逐项记录在各车型文档。v0.2.0、v0.3.0、v0.4.0 的记录错误已分别在 [勘误记录 v0.2.0](docs/勘误记录-v0.2.0.md)、[勘误记录 v0.4.0](docs/勘误记录-v0.4.0.md)、[勘误记录 v0.5.0](docs/勘误记录-v0.5.0.md) 中说明并修正。

## 覆盖范围与边界

官网目录覆盖 12 个车系入口，包括配置预览状态仍需核对的 T03 和 C01。逐字段配置库覆盖 C10 2027 款 4 版、C11 2027 款 5 版、C16 2027 款 8 版。其他车系的配置和套餐按各自的官方摘录及实测组合查询。具体选装组合、当期活动和分期合同以对应订单为准。

v0.5.0 起，质保与订车部分**部分补齐**：C11 的《车主基础服务权益告知书》与官方公告的《定购须知》拿到全文。但 **C10、C16 的告知书本次未找到**（按同名规则尝试 404，不能据此断定官方未公开），二者基础质保条款仍属未确认；**服务网点列表读不到**（页面脚本渲染，只拿到筛选控件）；**交付周期、辅助驾驶收费、常规保养价格、保险/上牌/贷款费率**无公开依据。这四类只能给核验清单与查询入口，不给条款、地址、时长与费用。

不读取车主账号或实时车辆数据，不定位，不执行车控，不提供未经手册支持的菜单步骤、故障诊断或维修指令。不承诺交付时间、优惠幅度、OTA 时间表或辅助驾驶开通范围。

[同名版型核对脚本](scripts/wuling_passenger.py)适用于五菱扬光、扬光 L、扬光 Pro 和宏光增程版。用 `python -X utf8 scripts/wuling_passenger.py --budget 100000 --min-seats 5` 按预算和出行人数筛选，指定布局时将人数参数换成 `--seats` 加目标座位数。列号从配置表第一个版型起算。目录在售标志、价格范围或用途待核的结果不纳入已核候选。脚本未核的其他选装和成交金额须另查。整包标价可用于试算，单项能否选购以及实际加价还需核对书面订单。实测进度详见[客户端记录](tests/client-test-all-models.md)。

## 验证状态

| 项目 | 验证结果 |
|---|---|
| 事实与派生视图 | 261 条事实、17 版、3 组冲突、16 个预算用例、3 个分期算例通过校验 |
| 旧版回归 | 25 个自测场景、83 条断言通过，12 个反例被拦截 |
| v0.7.540 离线回归 | 654 个单元测试通过，包含三种 ZIP 回读、包内脚本复算、报价、车型目录及跨版错列检查 |
| 历史资料回查 | [来源目录](source/china-nev-guide/references/sources.json) |
| WorkBuddy | [客户端实答与待验项目](tests/client-test-all-models.md) |

在仓库根目录运行：

```sh
python -X utf8 scripts/facts.py check
python -X utf8 scripts/facts.py selftest
python -X utf8 scripts/facts.py atest
python -X utf8 docs/evidence/reproduce-v0.5.3-checker.py
python -X utf8 scripts/review_batch.py
python -X utf8 scripts/check_candidate.py
```

**已撤回的评分：** v0.3.0 的「58/60、96.7%」（6 道题预期本身有错）、v0.4.0 的「80/80、完整通过率 84.6%」（有错题被判成对题）。撤回说明见 [勘误记录 v0.5.0](docs/勘误记录-v0.5.0.md)。

已验与待验项目按原题、构建和入口记录在[回归清单](tests/iteration.json)。本批清单仅覆盖已登记的场景。全市场覆盖仍在扩展。查看[2026 年 11 月榜单覆盖清单](tests/market-audit-2026-11.json)，可按车系、版型、题目及实际测试版本复核。

## 项目结构

- `source/china-nev-guide/` 为技能入口及车系、订购和报价参考材料。
- `packages/v0.7.540/` 包含当前三种格式和回读摘要。旧版产物按版本保存。
- `scripts/facts.py` 校验事实、预算与分期并生成视图。`scripts/build_packages.py` 从源码生成三包，使用 Python 标准库。
- `test-cases.md`：80 题验收测试集（60 回归 + 20 购车场景）+ K 组 A01–A14 确定性反例。
- `tests/`：预期答案与资料审查、客户端实测清单、独立复核工作表、历史离线回归记录（已标注撤回）。
- `docs/`：资料缺口清单、勘误记录、交付摘要、官方页面采集摘录与原始提取件。

## 许可证

MIT 许可证适用于本仓库自行编写的技能指令、专家提示词、配置与资料整理。第三方网页、商标及其他权利由其各自权利人保留，详见 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 反馈

欢迎通过 GitHub Issues 报告资料链接失效、版本混淆或包导入问题。提交时请描述地区、车系、年款／配置与资料日期，不要提交车主账号、验证码、车辆识别号、定位或其他个人车辆信息。

## 依赖与权利说明

非官方新能源汽车导购与报价核对工具。使用 Python 进行本地计算，实时信息需联网查车企官网。品牌、网页及资料权利归原权利人。 原创部分采用 MIT。详见 [随包声明](source/china-nev-guide/NOTICE.txt)。发布前运行 `python verify_rights.py 发行包.zip`，逐一检查技能及专家包。
