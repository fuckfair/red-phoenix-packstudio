<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import {
  listLoadingPlans,
  listNestingBatches,
  listTasks,
  type CaptureViewTab,
  type LoadingPlanSummary,
  type NestingBatchSummary,
  type PackagingTask,
} from "../lib/tauri";

type GuideTargetTab =
  | "wizard"
  | "tasks"
  | "capture"
  | "batch_nesting"
  | "crate_loading"
  | "reports"
  | "materials"
  | "equipment"
  | "settings";

type TaskSubTab = "info" | "box" | "trials" | "audit";

interface GuideStep {
  num: number;
  id: string;
  title: string;
  shortTitle: string;
  phase: string;
  purpose: string;
  entryPath: string;
  keyParams: string[];
  commonMistakes: string[];
  targetTab: GuideTargetTab;
  demoTaskCode?: string;
  demoTaskHint?: string;
  openDesign?: boolean;
  designViewTab?: CaptureViewTab;
  taskSubTab?: TaskSubTab;
  recallDemoBatch?: boolean;
  recallDemoPlan?: boolean;
  secondaryAuditCode?: string;
  secondaryAuditLabel?: string;
  actionLabel: string;
}

interface DemoCaseMeta {
  code: string;
  typeLabel: string;
  title: string;
  highlight: string;
  failureFixBadge?: string;
}

const DEMO_CASES: DemoCaseMeta[] = [
  {
    code: "DEMO-PS-V1-FLAT",
    typeLabel: "平面书画",
    title: "【演示】平面书画样张",
    highlight: "10 mm 单层薄垫 · 囊匣平放 · 含三视图与试装记录",
  },
  {
    code: "DEMO-PS-V1-BOWL",
    typeLabel: "低矮瓷器",
    title: "【演示】低矮瓷器样件",
    highlight: "20 mm × 2 层浅腹随型 · 含双次试装与修正留痕",
    failureFixBadge: "失败→修正：间隙 5.0 mm 过松 → 改 3.0 mm",
  },
  {
    code: "DEMO-PS-V1-VASE",
    typeLabel: "瓶体",
    title: "【演示】三视图瓶体样件",
    highlight: "俯/正/侧三视图 · 30 mm × 4 层上小下大 + 近似 3D",
  },
  {
    code: "DEMO-PS-V1-ORNAMENT",
    typeLabel: "异形摆件",
    title: "【演示】异形摆件样件",
    highlight: "30 mm × 3 层 + L2 凸耳支撑块 · 已定稿锁定",
    failureFixBadge: "失败→修正：轮廓漏边 142.0 mm → 人工补全 160.0 mm",
  },
  {
    code: "DEMO-PS-V1-DING",
    typeLabel: "青铜大件",
    title: "【演示】大件青铜鼎样件",
    highlight: "50 mm 高密 EVA · 超台面分板 · 航空箱专运已装箱",
    failureFixBadge: "失败→修正：自动标定 3/4 缺角 → 手动钢尺 0.80 px/mm",
  },
];

const emit = defineEmits<{
  (e: "open-tab", tab: GuideTargetTab): void;
  (e: "open-task", taskId: number, subTab?: TaskSubTab | null): void;
  (e: "open-task-design", task: PackagingTask, viewTab?: CaptureViewTab | null): void;
  (e: "open-batch-record", batchId: number): void;
  (e: "open-loading-plan", planId: number): void;
}>();

const tasks = ref<PackagingTask[]>([]);
const batches = ref<NestingBatchSummary[]>([]);
const loadingPlans = ref<LoadingPlanSummary[]>([]);
const loadingTasks = ref<boolean>(false);
type GuideRouteMode = "photo" | "scan";
const guideRoute = ref<GuideRouteMode>("photo");
const activeStepId = ref<string>("create-task");
const notice = ref<string | null>(null);

const STEPS: GuideStep[] = [
  {
    num: 1,
    id: "create-task",
    title: "建任务（文物信息与朝向建档）",
    shortTitle: "建任务",
    phase: "接单建档",
    purpose:
      "为每件文物建立独立包装任务，绑定编号、长宽高（mm）、重量（g）、包装等级、内衬材料与加工设备，并如实记录文物保护人员决定的摆放朝向。",
    entryPath: "顶部导航「任务」→ 右上角「+ 新建任务」",
    keyParams: [
      "文物名称与任务编号（如 RP-2026-001，打印标签与 DXF 刻标共用）",
      "器物外廓长/宽/高（单位统一 mm）与重量（g，用于 GB/T 23862 箱型分档）",
      "绑定内衬材料（建议选「在用」无酸 EPE / EVA；未定版材料定稿前会被拦截）",
      "摆放朝向说明与决定人（本软件仅如实记录，不替文保人员做朝向决定）",
    ],
    commonMistakes: [
      "误填厘米当毫米：例如 20 cm 错填成 20，应填写 200 mm。",
      "未选材料或误选「酸性纸板（禁用示例）」导致后续定稿红黄灯阻断。",
    ],
    targetTab: "tasks",
    demoTaskCode: "DEMO-PS-V1-FLAT",
    demoTaskHint: "演示任务：平面书画样张（草稿）",
    actionLabel: "去「任务」实操（演示平面书画）",
  },
  {
    num: 2,
    id: "three-view-capture",
    title: "三视图取型（俯视 / 正面 / 侧面拍照导入）",
    shortTitle: "三视图取型",
    phase: "拍照取型",
    purpose:
      "先导入俯视正射照确定平面外廓；若器物上下粗细变化明显（如瓶颈细、瓶腹宽），再补导正面与侧面平拍照，提取高度剖面自动算出每层缩放比。",
    entryPath: "任务列表点击「打开设计」→ 顶部三视图切换「俯视图 / 正面图 / 侧面图」",
    keyParams: [
      "俯视图：相机垂直向下正拍，器物居中、背景尽量纯色无杂物",
      "正面图 / 侧面图：相机镜头与器物中段同高平拍，竖放标定板或钢尺紧贴中轴平面",
      "能力边界：三视图为照片路线上限；深空腔、镂空或复杂曲面请改走三维扫描",
    ],
    commonMistakes: [
      "斜拍或仰拍瓶体导致高度剖面畸变，应保持相机水平同高。",
      "忘记在正面/侧面图独立做两点标定，直接生成分层会退回等比缩放。",
    ],
    targetTab: "capture",
    demoTaskCode: "DEMO-PS-V1-VASE",
    demoTaskHint: "演示任务：三视图瓶体样件（含俯/正/侧三图与上小下大缩放）",
    openDesign: true,
    designViewTab: "front",
    actionLabel: "打开三视图瓶体实操",
  },
  {
    num: 3,
    id: "calibration",
    title: "标定（像素到毫米精确换算）",
    shortTitle: "标定",
    phase: "拍照取型",
    purpose:
      "建立照片像素与真实物理尺寸的换算比例（px/mm），并自动纠正拍摄透视畸变，保证切割尺寸误差控制在工艺允许范围内。",
    entryPath: "「取型」右侧面板「1. 标定与透视校正（mm）」",
    keyParams: [
      "整板标定 / 4 标记板模式：选择对应背景垫预设（400×300 / 600×400 / 800×600 / 1200×800 mm 档）",
      "手动两点模式：在照片钢尺上点选 P1 / P2，输入真实长度（如 100 mm）",
      "高度补偿（俯视透视）：高件器物（如 H > 80 mm）勾选并填写器物高度 H 与拍摄距离 D（mm）",
    ],
    commonMistakes: [
      "四角定位码被遮挡或反光导致识别失败：清开遮挡物或切换「手动两点」标定。",
      "高件器物未开高度补偿导致槽口偏大（近大远小透视误差）。",
    ],
    targetTab: "capture",
    demoTaskCode: "DEMO-PS-V1-DING",
    demoTaskHint: "演示任务：青铜大件（含自动 ArUco 缺角失败 → 手动钢尺标定修正记录）",
    openDesign: true,
    designViewTab: "top",
    secondaryAuditCode: "DEMO-PS-V1-DING",
    secondaryAuditLabel: "查看标定失败→修正前后数值",
    actionLabel: "打开青铜大件标定实操",
  },
  {
    num: 4,
    id: "contour-edit",
    title: "轮廓修正（自动分割 + 外扩间隙 + 拖点精修）",
    shortTitle: "轮廓修正",
    phase: "拍照取型",
    purpose:
      "从标定后照片自动提取器物边界，按材料弹性与防碰要求外扩留边间隙（mm），并在画布上手动拖动/删减节点修正阴影或反光导致的毛刺。",
    entryPath: "「取型」右侧「2. 背景分割」「3. 外扩间隙、拟合与节点修正」",
    keyParams: [
      "前景明暗模式：自动 / 暗主体 / 亮主体，配合灰度阈值滑块或「自动识别阈值」",
      "外扩间隙（mm）：默认安全下限 2 mm（低于 2 mm 定稿红灯阻断，大于 15 mm 黄灯提示确认）",
      "简化 / 样条容差：默认 0.5 mm；画布可直接拖动蓝色节点、双击删点，支持 ⌘Z 撤销",
    ],
    commonMistakes: [
      "把外扩间隙设为 0 mm 忘了加留边，导致内衬偏紧且定稿时触发红灯拦阻。",
      "器物投影被当成轮廓一部分：调高阈值或拖动轮廓节点将阴影边拉回本体。",
    ],
    targetTab: "capture",
    demoTaskCode: "DEMO-PS-V1-ORNAMENT",
    demoTaskHint: "演示任务：异形摆件（含轮廓漏边 142.0 mm → 人工修正 160.0 mm 记录）",
    openDesign: true,
    designViewTab: "top",
    secondaryAuditCode: "DEMO-PS-V1-ORNAMENT",
    secondaryAuditLabel: "查看轮廓漏边→修正前后数值",
    actionLabel: "打开异形轮廓实操",
  },
  {
    num: 5,
    id: "layering",
    title: "分层（EPE 板厚配层与支撑块）",
    shortTitle: "分层",
    phase: "内衬设计",
    purpose:
      "根据器物总高（mm）与在用板厚规格（10/20/30/50 mm）自动计算层数，结合三视图剖面逐层缩放（上小下大），并在需要承托的层添加支撑块（SUPPORT）。",
    entryPath: "「取型」右侧「5. 分层内衬方案（mm）」",
    keyParams: [
      "器物高度（mm）与材料板厚（mm）：系统自动算层，分层总高须覆盖器物高度",
      "三视图剖面缩放：开启后瓶体自动呈现底层大、顶层小（如 L1 100% → L4 46%）",
      "支撑块：悬空或脆弱部位可添加矩形/圆形/自由多边形支撑块，自动随 DXF 导出至 SUPPORT 图层",
    ],
    commonMistakes: [
      "所选板厚超过绑定设备的最大切厚（如振动刀 50 mm），应换薄板分层或换设备。",
      "分层总高小于器物高度超过允差（默认 0.5 mm），定稿合理性检查会红灯阻断。",
    ],
    targetTab: "capture",
    demoTaskCode: "DEMO-PS-V1-VASE",
    demoTaskHint: "演示任务：三视图瓶体样件（4 层上小下大 + 近似 3D）",
    openDesign: true,
    designViewTab: "preview3d",
    actionLabel: "查看瓶体分层与近似 3D",
  },
  {
    num: 6,
    id: "nesting-batch",
    title: "排版 / 多任务拼板（省料试算与余料复用）",
    shortTitle: "排版 / 拼板",
    phase: "下料排版",
    purpose:
      "将单任务各层或多件同材同厚任务排入标准板材（mm），自动校验零重叠零越界并叠加刀宽补偿，按包围盒占比分摊材料成本（仅计材料费，不含人工）。",
    entryPath: "单任务在「取型」第 6 节；多任务在顶部「拼板批次」",
    keyParams: [
      "板材尺寸（如 2000×1200 / 1200×1000 mm）、板材留边（10 mm）、件间间距（10 mm）",
      "省料规则试算：可一键对比不同板厚/板材/旋转角度的用板数与材料费（只给建议不改图）",
      "大件超台面分板：如大件青铜鼎超出单板幅面会自动拆成多张板（S1/S2）明确标注",
      "余料登记与复用：检出宽高 ≥ 200 mm 的整块余料入库，下次排版优先销账复用",
    ],
    commonMistakes: [
      "不同材料或不同板厚的任务勾选在一起：系统会自动分组成独立板材，不会混排到同一张板。",
      "未保存拼板批次：只有点击「保存生产批次」后，耗材成本才会写入任务与月度成本报表。",
    ],
    targetTab: "batch_nesting",
    recallDemoBatch: true,
    demoTaskHint: "演示数据含 2 个拼板批次（覆盖 5 案例，当月 + 上月）与 2 块可用余料",
    actionLabel: "打开演示拼板批次实操",
  },
  {
    num: 7,
    id: "box-calc",
    title: "箱体计算（GB/T 23862 囊匣 / 木箱内外尺寸）",
    shortTitle: "箱体计算",
    phase: "箱体与标签",
    purpose:
      "按内衬外尺寸自动加上四周/上下缓冲余量与箱壁厚度（mm），依据重量按 GB/T 23862 自动推荐箱型（≤30kg 囊匣、30–200kg 木箱、200–500kg 滑木箱、>500kg 超档预警），生成可手算核对的透明公式。",
    entryPath: "「任务」→ 选中任务 → 右侧详情「箱体 / 囊匣」子页签",
    keyParams: [
      "内衬长/宽/高（自动取自分层或轮廓包围盒，也可手工微调）",
      "四周缓冲余量、上下缓冲余量、箱壁厚度（mm）与箱盖高度占比（如 25%）",
      "点击「保存箱体计算结果到任务」后，包装单元外尺寸自动同步给标签、外箱装载与作业单",
    ],
    commonMistakes: [
      "忘了点「保存箱体计算结果到任务」，导致「外箱装载」读取不到该任务的包装单元外尺寸。",
      "重量未填（默认按 ≤30kg 估算）：务必核实器物重量（g）避免选错箱型承载档位。",
    ],
    targetTab: "tasks",
    demoTaskCode: "DEMO-PS-V1-ORNAMENT",
    taskSubTab: "box",
    demoTaskHint: "演示任务：异形摆件样件（含完整 GB/T 23862 计算公式）",
    actionLabel: "打开演示箱体计算页",
  },
  {
    num: 8,
    id: "labels",
    title: "打印标签（A4 拼版 / 热敏单枚矢量 PDF）",
    shortTitle: "标签",
    phase: "箱体与标签",
    purpose:
      "批量或单件导出内嵌中文字体与二维码的包装单元标签 PDF，清晰标注任务编号、文物名、包装单元外尺寸（mm）、重量（kg/g）、朝向与易碎警示。",
    entryPath: "「任务」列表顶部「打印标签 PDF」或任务详情内「打印标签 PDF」",
    keyParams: [
      "A4 多枚拼版（推荐 2×4，单枚 95×66 mm，可勾选虚线裁切线）",
      "单枚热敏标签模式（支持 100×150 / 70×50 mm 等自定义尺寸与份数）",
      "导出标准矢量 PDF，不绑定特定打印机驱动，任意电脑均可直接打印",
    ],
    commonMistakes: [
      "未先保存箱体尺寸就打标签：标签上会显示「未计算」，建议先完成第 7 步箱体计算。",
    ],
    targetTab: "tasks",
    demoTaskCode: "DEMO-PS-V1-ORNAMENT",
    taskSubTab: "box",
    demoTaskHint: "演示任务：异形摆件样件（包装单元尺寸与标签字段齐备）",
    actionLabel: "打开演示标签与箱体页",
  },
  {
    num: 9,
    id: "crate-loading",
    title: "外箱装载（三维排布 + 2D 俯视 / 3D 立体核查）",
    shortTitle: "外箱装载",
    phase: "整箱发运",
    purpose:
      "把多件已计算外尺寸的包装单元装入标准木箱或航空减震箱，严格执行严禁倒置、不可堆叠、重下轻上、件间缓冲间隙与承重上限，提供 2D 分层俯视图与可旋转 3D 立体视图双视角核查重心与装车顺序。",
    entryPath: "顶部导航「外箱装载」→ 勾选外箱与任务 →「计算三维装载方案」",
    keyParams: [
      "件间缓冲间隙（默认 20 mm，同层隔条与层间垫板均按此值校验）",
      "单件约束：朝向限制（此面朝上 / 平放 / 严禁倒置）、是否可堆叠、易碎等级",
      "视图切换：在结果区可一键切换「分层俯视图 (2D)」与「三维立体视图 (3D)」，并按层隔离查看",
    ],
    commonMistakes: [
      "只看「仅已定稿」找不到草稿任务：勾选框可按需取消以提前预演未定稿任务。",
      "超尺寸箱件会被明确列在「未装入清单」并给建议，绝不静默丢件。",
    ],
    targetTab: "crate_loading",
    recallDemoPlan: true,
    demoTaskHint: "演示数据含 2 个多件多层装载单（覆盖全部 5 案例，含严禁倒置与不可堆叠件）",
    actionLabel: "打开演示装载单（2D/3D）",
  },
  {
    num: 10,
    id: "work-order",
    title: "作业单与图纸导出（DXF / 一页 A4 PDF / 外协 ZIP）",
    shortTitle: "作业单",
    phase: "生产交付",
    purpose:
      "生成车间切割与装配直接可用的生产交付包：包含抽稀精度 ≤ 0.1 mm 的分层/排版 DXF、单页 A4 生产作业单 PDF（含照片、轮廓、材料表、分层、朝向、二维码、验收栏）以及一键外协 ZIP 包。",
    entryPath: "「取型」右侧「7. 导出 DXF / 作业单 / 外协包」或「任务」详情「导出作业单 PDF」",
    keyParams: [
      "分层 DXF：支持「一文件多图层（L1_CUT / L1_MARK / L1_DIM）」或「一层一个文件」",
      "导出前自动触发合理性检查：红灯项阻断，黄灯项须勾选确认并填理由写入留痕",
      "外协设备档案可直接导出外协 ZIP（含 DXF + 作业单 PDF + 材料表 CSV）",
    ],
    commonMistakes: [
      "未定版材料导出时未填放行理由：按弹窗提示填写至少 2 字理由后即可放行并留痕。",
      "导出到只读目录失败：更换有写入权限的本地或共享文件夹重试。",
    ],
    targetTab: "capture",
    demoTaskCode: "DEMO-PS-V1-ORNAMENT",
    demoTaskHint: "演示任务：异形摆件样件（全流程齐备）",
    openDesign: true,
    actionLabel: "去「取型」导出作业单",
  },
  {
    num: 11,
    id: "trial-fitting",
    title: "试装（记录贴合度并一键回写间隙修正）",
    shortTitle: "试装",
    phase: "试装验证",
    purpose:
      "内衬试切后用样品试装，在系统内登记贴合度评价（过紧/偏紧/贴合良好/偏松/过松）、建议间隙修正值（mm）及现场照片，可一键将修正值回写至取型外扩参数重新出图。",
    entryPath: "「任务」→ 选中任务 → 右侧详情「试装」子页签",
    keyParams: [
      "贴合度评价 + 间隙修正值（mm，如偏紧时填 +1.0 mm，偏松时填 -1.0 mm）",
      "「应用间隙修正到设计」按钮：自动更新取型项目的全局外扩并记入审计留痕",
      "可上传试装照片存档，随 .rppack 项目文件一并打包留底",
    ],
    commonMistakes: [
      "试装偏紧直接手工改 DXF 而不回写任务：会导致系统图纸与实际包装不一致，应走系统回写。",
    ],
    targetTab: "tasks",
    demoTaskCode: "DEMO-PS-V1-BOWL",
    taskSubTab: "trials",
    demoTaskHint: "演示任务：低矮瓷器（含失败→修正记录：间隙 5.0 mm 过松改 3.0 mm 复测通过）",
    secondaryAuditCode: "DEMO-PS-V1-BOWL",
    secondaryAuditLabel: "查看 5.0 mm→3.0 mm 修正留痕",
    actionLabel: "打开试装与间隙修正实操",
  },
  {
    num: 12,
    id: "finalize",
    title: "定稿与装箱锁定（红黄灯门禁 + 版本留痕）",
    shortTitle: "定稿",
    phase: "审核归档",
    purpose:
      "确认试装无误后执行定稿锁定，防止误改生产图纸；如需修改必须新建版本（v2）保留历史。所有定稿、强制放行理由与装箱状态均写入不可篡改留痕。",
    entryPath: "「任务」详情顶部「定稿并锁定设计」→ 定稿后可点「标记已装箱」",
    keyParams: [
      "合理性检查红灯项（如间隙 < 2 mm、分层总高不足）严禁定稿，必须先回取型修正",
      "合理性检查黄灯项（如未定版材料、间隙 > 15 mm）须勾选确认并填放行理由留痕",
      "可随时导出单任务 .rppack 项目归档包（带完整性校验，可跨电脑完整恢复）",
    ],
    commonMistakes: [
      "已定稿锁定后想改参数发现输入框灰掉：点击「新建版本 (v2)」即可在保留 v1 存档的前提下继续改图。",
    ],
    targetTab: "tasks",
    demoTaskCode: "DEMO-PS-V1-DING",
    taskSubTab: "audit",
    demoTaskHint: "演示任务：大件青铜鼎样件（已定稿并已装箱锁定，含完整留痕）",
    actionLabel: "打开定稿与留痕页",
  },
  {
    num: 13,
    id: "backup",
    title: "备份与恢复（本地 / NAS 自动备份 + 安全恢复）",
    shortTitle: "备份",
    phase: "运维保障",
    purpose:
      "保障车间数据零丢失：完整打包本地数据与全部照片并自动做完整性校验，支持每日自动备份（默认保留 7 份，可指向 NAS 共享目录）与恢复前自动留底。",
    entryPath: "顶部导航「设置与关于」→「数据备份与定时自动备份」",
    keyParams: [
      "备份目标目录：支持本地目录或 NAS 共享目录（如 /Volumes/NAS/packstudio）",
      "恢复前自动核验文件完整并先为当前数据生成安全副本，防止误操作覆盖",
      "清旧重置与演示导入前也会自动先做完整备份并回显备份路径",
    ],
    commonMistakes: [
      "请勿直接手动复制数据库文件，容易遗漏未写入记录；务必通过软件内「立即备份」导出完整备份目录。",
    ],
    targetTab: "settings",
    demoTaskHint: "可在「设置与关于」查看备份目录、立即备份或管理演示/标准数据",
    actionLabel: "去「设置与关于」管理备份",
  },
];

const SCAN_STEPS: GuideStep[] = [
  {
    num: 1,
    id: "scan-import",
    title: "导入模型（STL / OBJ / PLY 网格 + 单位校验）",
    shortTitle: "导入",
    phase: "三维扫描",
    purpose:
      "将三维扫描仪（如 POP 4 / Revo Scan）导出的三角网格模型导入当前任务，系统自动检查包围盒单位并在异常时提供显式倍率换算，绝不静默缩放。",
    entryPath: "顶部导航「取型」→ 切换「三维扫描」→ 步骤 1「导入模型」（或文件夹监听自动弹窗）",
    keyParams: [
      "支持 STL / OBJ / PLY 三角网格文件（点云文件须先在扫描软件中完成融合建网）",
      "单位校验：疑似米（m）或厘米（cm）导出时，弹窗给出 ×1000 / ×10 换算后尺寸，确认后再存入任务",
      "设备绑定：可从设备库选择扫描仪型号，或一键导入演示瓶体 STL 快速演练",
    ],
    commonMistakes: [
      "直接导入未建网的点云 PLY：系统会提示回 Revo Scan 执行「融合 → 建网（Mesh）」后再导入。",
      "未核对单位换算弹窗就直接保持原值，导致 240 mm 器物按 0.24 mm 导入。",
    ],
    targetTab: "capture",
    openDesign: true,
    designViewTab: "scan",
    demoTaskHint: "与拍照取型数据各自保留，切换模式不丢失模型",
    actionLabel: "去「三维扫描」导入模型",
  },
  {
    num: 2,
    id: "scan-pose",
    title: "模型摆正（自动建议 / 三点定底面 / 手动微调）",
    shortTitle: "摆正",
    phase: "姿态校正",
    purpose:
      "将扫描坐标系下的倾斜模型底面放平、Z 轴对齐真实高度，对比摆正前后尺寸（mm）与任务录入尺寸的偏差（超 5 mm 自动标黄），确认后再写回任务。",
    entryPath: "「取型 → 三维扫描」→ 步骤 2「摆正」",
    keyParams: [
      "自动摆正（仅建议预览）：分析主轴与底面平面并展示前后尺寸，确认后才写入数据库",
      "三点定底面：自动切换仰视底面、边缘吸附拾取，选满 3 点后先看扶正前后对比再确认",
      "手动微调：支持 XYZ 角度输入与 ±90° 快捷翻转，原始扫描文件保持无损",
    ],
    commonMistakes: [
      "在 3D 视图里拖动旋转后以为已摆正：鼠标拖拽只改查看视角，必须确认建议、确认扶正或点「保存手动姿态」。",
      "矮宽器物（碗/盘）自动建议置信度低时强行采用：应改用「三点定底面」指定底面。",
    ],
    targetTab: "capture",
    openDesign: true,
    designViewTab: "scan",
    demoTaskHint: "支持边缘吸附拾取、拖拽不误选点、确认后才保存",
    actionLabel: "去「三维扫描」摆正模型",
  },
  {
    num: 3,
    id: "scan-layers",
    title: "生成分层（按板厚沿 Z 轴切片 + 外扩间隙）",
    shortTitle: "生成分层",
    phase: "内衬设计",
    purpose:
      "基于摆正后的真实三维网格，按所选内衬材料与层厚（10/20/30/50 mm）沿高度逐层切出截面外包轮廓，并四周自动外扩留边间隙（默认 5 mm）。",
    entryPath: "「取型 → 三维扫描」→ 步骤 3「生成分层」",
    keyParams: [
      "材料、层厚（mm）与间隙（默认 5 mm）同行配置，预计层数随高度与层厚实时计算",
      "安全下限：间隙低于 2 mm 会触发定稿红灯阻断，大于 15 mm 触发黄灯确认",
      "各层截面外轮廓与原始模型截面可逐层核对，避免过紧碰伤器物",
    ],
    commonMistakes: [
      "未摆正就直接切片导致内衬槽口歪斜，应先完成第 2 步摆正并确认。",
      "层厚超过绑定加工设备的最大切厚，应换薄板分层或调整加工设备。",
    ],
    targetTab: "capture",
    openDesign: true,
    designViewTab: "scan",
    demoTaskHint: "间隙默认 5 mm · 预计层数实时计算",
    actionLabel: "去「三维扫描」生成分层",
  },
  {
    num: 4,
    id: "scan-nesting",
    title: "排版（整板下料排样与多任务拼板）",
    shortTitle: "排版",
    phase: "下料排版",
    purpose:
      "将三维切片生成的各层内衬排入标准板材（mm），自动执行零重叠零越界校验并叠加刀宽，保存批次后登记整块余料并按占比分摊材料费。",
    entryPath: "扫描步骤条点击「4 排版」或顶部导航「拼板批次」",
    keyParams: [
      "板材长宽（如 2000×1200 mm）、留边（10 mm）、件间间距（10 mm）与旋转开关",
      "同材同厚自动归组拼板，支持整块余料（≥ 200 mm）登记与下次销账复用",
      "保存生产批次后，任务排版进度自动打勾并同步材料成本",
    ],
    commonMistakes: [
      "排完版忘记点「保存生产批次」，导致任务进度未更新且成本报表缺记录。",
    ],
    targetTab: "batch_nesting",
    demoTaskHint: "三维切片分层与拍照分层共用同一套零重叠排版引擎",
    actionLabel: "去「拼板批次」执行排版",
  },
  {
    num: 5,
    id: "scan-jobsheet",
    title: "作业单（箱体尺寸计算与生产作业单 PDF / DXF）",
    shortTitle: "作业单",
    phase: "生产交付",
    purpose:
      "按三维切片分层尺寸完成 GB/T 23862 箱体 / 囊匣外尺寸计算，并导出切割 DXF 与单页 A4 生产作业单 PDF（含尺寸、材料表、分层清单、朝向与二维码）。",
    entryPath: "扫描步骤条点击「5 作业单」→ 任务详情「箱体 / 囊匣」与「导出作业单 PDF」",
    keyParams: [
      "核对四周/上下缓冲余量与箱壁厚度（mm），保存箱体计算结果以同步标签与外箱装载",
      "导出作业单与 DXF 前自动执行红黄灯合理性检查，黄灯项须填写放行理由留痕",
    ],
    commonMistakes: [
      "未保存箱体计算结果就直接导出作业单或标签，导致包装单元外尺寸显示「未计算」。",
    ],
    targetTab: "tasks",
    taskSubTab: "box",
    demoTaskHint: "自动继承三维切片分层的外廓尺寸（mm）",
    actionLabel: "去「任务 · 箱体与作业单」",
  },
  {
    num: 6,
    id: "scan-finalize",
    title: "定稿（试装复核、定稿锁定与 .rppack 归档）",
    shortTitle: "定稿",
    phase: "审核归档",
    purpose:
      "试装核对无误后执行定稿锁定，防止误改切割图纸；所有扫描模型、摆正姿态、分层参数与审核理由统一写入留痕，可随时导出 .rppack 归档包。",
    entryPath: "扫描步骤条点击「6 定稿」→ 任务详情顶部「定稿并锁定设计」",
    keyParams: [
      "红灯项（间隙 < 2 mm、总高不足等）阻断定稿，须回到扫描步骤修正",
      "定稿后如需微调，点击「新建版本」保留历史版本并继续编辑",
      "可随时导出单任务 .rppack 归档文件，跨电脑恢复完整设计数据",
    ],
    commonMistakes: [
      "定稿后发现界面锁定无法修改：点「新建版本」创建 v2 即可安全迭代。",
    ],
    targetTab: "tasks",
    taskSubTab: "audit",
    demoTaskHint: "定稿锁定后全部 6 步流程完成打勾",
    actionLabel: "去「任务 · 定稿与留痕」",
  },
];

const currentSteps = computed<GuideStep[]>(() =>
  guideRoute.value === "scan" ? SCAN_STEPS : STEPS
);

function selectGuideRoute(next: GuideRouteMode): void {
  if (guideRoute.value === next) return;
  guideRoute.value = next;
  activeStepId.value = next === "scan" ? SCAN_STEPS[0].id : STEPS[0].id;
  notice.value = null;
}

const activeStep = computed<GuideStep>(
  () => currentSteps.value.find((s) => s.id === activeStepId.value) ?? currentSteps.value[0]
);

const activeStepIndex = computed<number>(() =>
  currentSteps.value.findIndex((s) => s.id === activeStep.value.id)
);

const demoTaskCount = computed<number>(
  () => tasks.value.filter((t) => t.task_code.startsWith("DEMO-PS-V1-")).length
);

async function refreshTasks(): Promise<void> {
  loadingTasks.value = true;
  try {
    const [taskList, batchList, planList] = await Promise.all([
      listTasks(),
      listNestingBatches().catch(() => [] as NestingBatchSummary[]),
      listLoadingPlans().catch(() => [] as LoadingPlanSummary[]),
    ]);
    tasks.value = taskList;
    batches.value = batchList;
    loadingPlans.value = planList;
  } catch {
    // Non-fatal; guide still renders
  } finally {
    loadingTasks.value = false;
  }
}

function openDemoCase(
  taskCode: string,
  target: { mode: "task"; subTab: TaskSubTab } | { mode: "design"; viewTab: CaptureViewTab }
): void {
  notice.value = null;
  const matched = tasks.value.find((t) => t.task_code === taskCode);
  if (!matched) {
    notice.value = `尚未导入演示任务（${taskCode}），请先点右上角去「设置与关于」一键导入演示数据。`;
    emit("open-tab", target.mode === "design" ? "capture" : "tasks");
    return;
  }
  if (target.mode === "design") {
    emit("open-task-design", matched, target.viewTab);
  } else {
    emit("open-task", matched.id, target.subTab);
  }
}

function jumpToStep(step: GuideStep): void {
  notice.value = null;
  if (step.recallDemoBatch) {
    const demoBatch = batches.value.find((b) => b.batch_name.startsWith("【演示】")) ?? batches.value[0];
    if (demoBatch) {
      emit("open-batch-record", demoBatch.id);
      return;
    }
  }
  if (step.recallDemoPlan) {
    const demoPlan =
      loadingPlans.value.find((p) => p.plan_name.startsWith("【演示】")) ?? loadingPlans.value[0];
    if (demoPlan) {
      emit("open-loading-plan", demoPlan.id);
      return;
    }
  }
  if (step.demoTaskCode) {
    const matched = tasks.value.find((t) => t.task_code === step.demoTaskCode);
    if (matched) {
      if (step.openDesign) {
        emit("open-task-design", matched, step.designViewTab ?? "top");
      } else {
        emit("open-task", matched.id, step.taskSubTab ?? "info");
      }
      return;
    }
    notice.value = `尚未导入演示任务（${step.demoTaskCode}），已为您直接打开「${step.shortTitle}」对应工作区；如需用演示数据跟练，可点右上角去「设置与关于」一键导入。`;
  }
  if (guideRoute.value === "scan") {
    const preferredTask =
      tasks.value.find((t) => t.has_scan_model || t.capture_mode === "scan") ?? tasks.value[0];
    if (preferredTask) {
      if (step.openDesign) {
        emit("open-task-design", preferredTask, step.designViewTab ?? "scan");
        return;
      }
      if (step.targetTab === "tasks") {
        emit("open-task", preferredTask.id, step.taskSubTab ?? "info");
        return;
      }
    }
  }
  emit("open-tab", step.targetTab);
}

function goPrev(): void {
  const list = currentSteps.value;
  const idx = activeStepIndex.value;
  if (idx > 0) {
    activeStepId.value = list[idx - 1].id;
  }
}

function goNext(): void {
  const list = currentSteps.value;
  const idx = activeStepIndex.value;
  if (idx >= 0 && idx < list.length - 1) {
    activeStepId.value = list[idx + 1].id;
  }
}

onMounted(() => {
  void refreshTasks();
});
</script>

<template>
  <div class="guide-page">
    <div class="guide-container">
      <header class="guide-header">
        <div>
          <h2 class="guide-title">
            {{
              guideRoute === "scan"
                ? "车间作业使用流程（三维扫描 6 步操作指南 · 单位 mm）"
                : "车间作业使用流程（13 步标准操作指南 · 单位 mm）"
            }}
          </h2>
          <p class="guide-sub">
            按真实文物包装生产顺序编写，点击任意步骤查看操作目的、入口位置、关键参数与常见错误，并可直接带入演示任务一键跳转实操。
          </p>
        </div>
        <div class="guide-header-actions">
          <span :class="['demo-pill', demoTaskCount >= 5 ? 'is-ready' : 'is-empty']">
            {{
              loadingTasks
                ? "检测演示任务…"
                : demoTaskCount >= 5
                  ? `已就绪 ${demoTaskCount} 个全流程演示任务`
                  : `当前演示任务 ${demoTaskCount} 个`
            }}
          </span>
          <button
            type="button"
            class="btn-primary"
            @click="emit('open-tab', 'wizard')"
          >
            新人用「新建向导」一条线走到底 →
          </button>
          <button
            type="button"
            class="btn-secondary"
            @click="emit('open-tab', 'settings')"
          >
            去导入 / 管理演示数据 →
          </button>
        </div>
      </header>

      <div v-if="notice" class="guide-notice">
        {{ notice }}
      </div>

      <!-- Route selector: Photo capture (13 steps) vs 3D Scan (6 steps) -->
      <div class="guide-route-bar">
        <div
          class="guide-route-switch"
          role="group"
          aria-label="作业路线切换"
          data-testid="guide-route-switch"
        >
          <button
            type="button"
            class="guide-route-btn"
            :class="{ active: guideRoute === 'photo' }"
            :aria-pressed="guideRoute === 'photo'"
            data-testid="guide-route-photo"
            @click="selectGuideRoute('photo')"
          >
            拍照取型路线（13 步）
          </button>
          <button
            type="button"
            class="guide-route-btn"
            :class="{ active: guideRoute === 'scan' }"
            :aria-pressed="guideRoute === 'scan'"
            data-testid="guide-route-scan"
            @click="selectGuideRoute('scan')"
          >
            三维扫描路线（6 步）
          </button>
        </div>
        <span class="guide-route-note">
          {{
            guideRoute === "scan"
              ? "适用于异形、复杂曲面或高精度器物：导入三维网格 → 摆正 → 生成分层 → 排版 → 作业单 → 定稿。"
              : "适用于平面、瓷器、瓶体等常规器物：三视图拍照标定、轮廓修正到装箱归档。"
          }}
        </span>
      </div>

      <!-- Interactive flow map -->
      <nav
        class="flow-rail"
        :aria-label="guideRoute === 'scan' ? '三维扫描 6 步作业流程总览' : '13 步作业流程总览'"
        data-testid="guide-flow-rail"
      >
        <button
          v-for="step in currentSteps"
          :key="step.id"
          type="button"
          :class="['flow-chip', { active: step.id === activeStep.id }]"
          :data-testid="`guide-step-chip-${step.id}`"
          @click="activeStepId = step.id"
        >
          <span class="chip-num">{{ step.num }}</span>
          <span class="chip-text">{{ step.shortTitle }}</span>
        </button>
      </nav>

      <!-- Active step spotlight card with inline schematic diagram -->
      <section class="spotlight-card">
        <div class="spotlight-head">
          <div>
            <div class="spotlight-meta">
              <span class="step-badge">第 {{ activeStep.num }} / {{ currentSteps.length }} 步</span>
              <span class="phase-badge">{{ activeStep.phase }}</span>
              <span v-if="activeStep.demoTaskHint" class="hint-badge">{{ activeStep.demoTaskHint }}</span>
            </div>
            <h3 class="spotlight-title">{{ activeStep.title }}</h3>
          </div>
          <div class="spotlight-nav">
            <button
              type="button"
              class="btn-secondary"
              :disabled="activeStepIndex <= 0"
              @click="goPrev"
            >
              ← 上一步
            </button>
            <button
              type="button"
              class="btn-secondary"
              :disabled="activeStepIndex >= currentSteps.length - 1"
              @click="goNext"
            >
              下一步 →
            </button>
            <button
              v-if="activeStep.secondaryAuditCode"
              type="button"
              class="btn-secondary"
              @click="
                openDemoCase(activeStep.secondaryAuditCode!, { mode: 'task', subTab: 'audit' })
              "
            >
              {{ activeStep.secondaryAuditLabel || "查看修正前后留痕" }}
            </button>
            <button
              type="button"
              class="btn-primary"
              @click="jumpToStep(activeStep)"
            >
              {{ activeStep.actionLabel }} →
            </button>
          </div>
        </div>

        <div class="spotlight-body">
          <!-- Illustrated schematic SVG for workshop operators -->
          <div class="diagram-box" aria-hidden="true">
            <svg viewBox="0 0 320 170" class="step-svg">
              <rect x="4" y="4" width="312" height="162" rx="10" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.5" />
              <!-- Scan route schematics -->
              <template v-if="activeStep.id === 'scan-import'">
                <rect x="24" y="24" width="124" height="106" rx="6" fill="#eff6ff" stroke="#3b82f6" />
                <polygon points="86,40 116,58 116,96 86,114 56,96 56,58" fill="#60a5fa" opacity="0.45" stroke="#1d4ed8" stroke-width="2" />
                <text x="42" y="122" font-size="9.5" font-weight="600" fill="#1e3a8a">STL / OBJ / PLY</text>
                <rect x="164" y="24" width="132" height="106" rx="6" fill="#ecfdf5" stroke="#10b981" />
                <text x="176" y="48" font-size="10.5" font-weight="700" fill="#065f46">显式单位校验</text>
                <text x="176" y="70" font-size="9.5" fill="#334155">异常弹窗提示换算</text>
                <text x="176" y="88" font-size="9.5" fill="#334155">×1000 / ×10 预览</text>
                <text x="176" y="108" font-size="9.5" fill="#047857">绝不静默缩放</text>
                <text x="54" y="152" font-size="10" fill="#334155">导入三角网格 · 绑定扫描仪与尺寸核对</text>
              </template>
              <template v-else-if="activeStep.id === 'scan-pose'">
                <polygon points="56,116 96,42 126,56 86,130" fill="#fef3c7" stroke="#d97706" stroke-width="2" />
                <text x="58" y="142" font-size="9.5" fill="#92400e">摆正前（倾斜）</text>
                <path d="M138 84 L174 84" stroke="var(--accent)" stroke-width="2.2" />
                <polygon points="172,79 182,84 172,89" fill="var(--accent)" />
                <rect x="196" y="38" width="44" height="84" rx="5" fill="#dbeafe" stroke="#2563eb" stroke-width="2" />
                <circle cx="204" cy="122" r="3.5" fill="#dc2626" />
                <circle cx="218" cy="122" r="3.5" fill="#dc2626" />
                <circle cx="232" cy="122" r="3.5" fill="#dc2626" />
                <text x="184" y="142" font-size="9.5" font-weight="600" fill="#1e40af">三点定底面 / 扶正</text>
                <text x="48" y="158" font-size="9.5" fill="#475569">自动建议 · 三点吸附选点 · 前后尺寸对比确认</text>
              </template>
              <template v-else-if="activeStep.id === 'scan-layers'">
                <rect x="104" y="24" width="112" height="22" rx="4" fill="#bfdbfe" stroke="#2563eb" />
                <text x="122" y="39" font-size="10" font-weight="700" fill="#1e3a8a">L4 · 真实截面</text>
                <rect x="86" y="52" width="148" height="22" rx="4" fill="#93c5fd" stroke="#2563eb" />
                <text x="118" y="67" font-size="10" font-weight="700" fill="#1e3a8a">L3 · 外扩 +5 mm</text>
                <rect x="70" y="80" width="180" height="22" rx="4" fill="#60a5fa" stroke="#1d4ed8" />
                <text x="118" y="95" font-size="10" font-weight="700" fill="#ffffff">L2 · 外扩 +5 mm</text>
                <rect x="54" y="108" width="212" height="22" rx="4" fill="#2563eb" stroke="#1e3a8a" />
                <text x="118" y="123" font-size="10" font-weight="700" fill="#ffffff">L1 · 底面起始层</text>
                <text x="48" y="152" font-size="10" fill="#334155">沿 Z 轴逐层切片 · 间隙默认 5 mm · 实时算层</text>
              </template>
              <template v-else-if="activeStep.id === 'scan-nesting'">
                <rect x="20" y="24" width="280" height="110" rx="5" fill="#ffffff" stroke="#334155" stroke-width="2" />
                <rect x="30" y="34" width="76" height="44" rx="4" fill="#dbeafe" stroke="#2563eb" />
                <text x="54" y="60" font-size="10" font-weight="700" fill="#1e40af">L1</text>
                <rect x="114" y="34" width="76" height="44" rx="4" fill="#dcfce7" stroke="#16a34a" />
                <text x="138" y="60" font-size="10" font-weight="700" fill="#166534">L2</text>
                <rect x="30" y="86" width="160" height="38" rx="4" fill="#fef3c7" stroke="#d97706" />
                <text x="72" y="109" font-size="10" font-weight="700" fill="#92400e">L3–L8 · 零重叠校验</text>
                <rect x="200" y="34" width="90" height="90" rx="4" fill="#f1f5f9" stroke="#64748b" stroke-dasharray="5 3" />
                <text x="214" y="76" font-size="10" font-weight="600" fill="#475569">整块余料</text>
                <text x="216" y="92" font-size="9" fill="#64748b">≥ 200 mm</text>
                <text x="64" y="154" font-size="10" fill="#334155">同材同厚拼板 · 登记余料并分摊材料成本</text>
              </template>
              <template v-else-if="activeStep.id === 'scan-jobsheet'">
                <rect x="36" y="28" width="144" height="102" rx="6" fill="#fef3c7" stroke="#b45309" stroke-width="2" />
                <rect x="52" y="44" width="112" height="70" rx="4" fill="#ffffff" stroke="#d97706" stroke-dasharray="4 3" />
                <rect x="68" y="58" width="80" height="42" rx="4" fill="#dbeafe" stroke="#2563eb" />
                <text x="82" y="83" font-size="10" font-weight="700" fill="#1e40af">扫描内衬</text>
                <rect x="198" y="32" width="94" height="94" rx="6" fill="#ffffff" stroke="#334155" />
                <rect x="208" y="44" width="36" height="36" fill="#0f172a" />
                <text x="250" y="58" font-size="9" font-weight="700" fill="#111827">作业单</text>
                <text x="250" y="74" font-size="9" fill="var(--accent)">A4 PDF</text>
                <text x="208" y="102" font-size="9" fill="#334155">DXF + 尺寸表</text>
                <text x="48" y="152" font-size="10" fill="#334155">箱体尺寸核对 · 一页 A4 生产作业单导出</text>
              </template>
              <template v-else-if="activeStep.id === 'scan-finalize'">
                <rect x="28" y="34" width="76" height="86" rx="6" fill="#fef3c7" stroke="#d97706" />
                <text x="42" y="80" font-size="10" font-weight="700" fill="#92400e">试装复核</text>
                <path d="M108 77 L124 77" stroke="#64748b" stroke-width="2" />
                <rect x="126" y="34" width="76" height="86" rx="6" fill="#dcfce7" stroke="#16a34a" />
                <text x="140" y="80" font-size="10" font-weight="700" fill="#166534">定稿锁定</text>
                <path d="M206 77 L222 77" stroke="#64748b" stroke-width="2" />
                <rect x="224" y="34" width="68" height="86" rx="6" fill="#eff6ff" stroke="#2563eb" />
                <text x="234" y="80" font-size="10" font-weight="700" fill="#1e40af">.rppack</text>
                <text x="58" y="150" font-size="10" fill="#334155">红黄灯门禁校验 · 版本与模型全链路留痕</text>
              </template>
              <!-- Step 1: Task form -->
              <template v-else-if="activeStep.num === 1">
                <rect x="24" y="24" width="120" height="122" rx="6" fill="#ffffff" stroke="#94a3b8" />
                <rect x="34" y="38" width="70" height="10" rx="3" fill="var(--accent)" opacity="0.85" />
                <rect x="34" y="58" width="100" height="8" rx="3" fill="#cbd5e1" />
                <rect x="34" y="74" width="100" height="8" rx="3" fill="#cbd5e1" />
                <rect x="34" y="92" width="84" height="18" rx="4" fill="#fef3c7" stroke="#f59e0b" />
                <text x="42" y="104" font-size="9" fill="#92400e">朝向仅记录不建议</text>
                <rect x="164" y="24" width="132" height="122" rx="6" fill="#fff7ed" stroke="#fdba74" />
                <text x="176" y="46" font-size="11" font-weight="700" fill="#9a3412">统一单位 mm / g</text>
                <text x="176" y="68" font-size="10" fill="#475569">长×宽×高 (mm)</text>
                <text x="176" y="88" font-size="10" fill="#475569">绑定在用无酸材料</text>
                <text x="176" y="108" font-size="10" fill="#475569">绑定切割/外协设备</text>
              </template>
              <!-- Step 2: Three-view capture -->
              <template v-else-if="activeStep.num === 2">
                <rect x="18" y="26" width="86" height="104" rx="6" fill="#eff6ff" stroke="#3b82f6" />
                <circle cx="61" cy="76" r="24" fill="#60a5fa" opacity="0.45" stroke="#1d4ed8" stroke-width="2" />
                <text x="36" y="120" font-size="10" font-weight="600" fill="#1e3a8a">俯视 Top</text>
                <rect x="116" y="26" width="86" height="104" rx="6" fill="#ecfdf5" stroke="#10b981" />
                <polygon points="150,42 168,42 182,102 136,102" fill="#34d399" opacity="0.45" stroke="#047857" stroke-width="2" />
                <text x="132" y="120" font-size="10" font-weight="600" fill="#065f46">正面 Front</text>
                <rect x="214" y="26" width="86" height="104" rx="6" fill="#fef3c7" stroke="#f59e0b" />
                <polygon points="248,42 266,42 280,102 234,102" fill="#fbbf24" opacity="0.45" stroke="#b45309" stroke-width="2" />
                <text x="230" y="120" font-size="10" font-weight="600" fill="#92400e">侧面 Side</text>
                <text x="48" y="152" font-size="10" fill="#475569">平拍同高 · 提取上小下大高度剖面</text>
              </template>
              <!-- Step 3: Calibration -->
              <template v-else-if="activeStep.num === 3">
                <rect x="30" y="26" width="260" height="108" rx="6" fill="#e2e8f0" stroke="#64748b" />
                <rect x="38" y="34" width="18" height="18" fill="#0f172a" />
                <rect x="264" y="34" width="18" height="18" fill="#0f172a" />
                <rect x="38" y="108" width="18" height="18" fill="#0f172a" />
                <rect x="264" y="108" width="18" height="18" fill="#0f172a" />
                <line x1="56" y1="43" x2="264" y2="43" stroke="var(--accent)" stroke-dasharray="4 3" stroke-width="1.5" />
                <text x="122" y="39" font-size="10" font-weight="700" fill="var(--accent)">DX mm (如 600)</text>
                <ellipse cx="160" cy="82" rx="46" ry="26" fill="#3b82f6" opacity="0.35" stroke="#1d4ed8" stroke-width="2" />
                <text x="64" y="154" font-size="10" fill="#334155">四角 ArUco 透视校正 / 手动两点标定 → px/mm</text>
              </template>
              <!-- Step 4: Contour & Offset -->
              <template v-else-if="activeStep.num === 4">
                <polygon points="90,46 218,38 242,84 224,126 112,134 74,94" fill="none" stroke="#dc2626" stroke-width="2" stroke-dasharray="6 4" />
                <polygon points="100,54 208,48 228,84 214,116 118,124 88,92" fill="#dbeafe" stroke="#2563eb" stroke-width="2" />
                <circle cx="100" cy="54" r="4" fill="#ffffff" stroke="#2563eb" stroke-width="2" />
                <circle cx="208" cy="48" r="4" fill="#ffffff" stroke="#2563eb" stroke-width="2" />
                <circle cx="228" cy="84" r="4" fill="#ffffff" stroke="#2563eb" stroke-width="2" />
                <circle cx="214" cy="116" r="4" fill="#ffffff" stroke="#2563eb" stroke-width="2" />
                <text x="120" y="88" font-size="11" font-weight="700" fill="#1e40af">蓝: 实测轮廓</text>
                <text x="116" y="104" font-size="10" font-weight="600" fill="#b91c1c">红虚: 外扩 +5 mm</text>
                <text x="72" y="154" font-size="10" fill="#334155">拖点精修节点 · 安全间隙 ≥ 2 mm</text>
              </template>
              <!-- Step 5: Layering (Tapered vase L1..L4) -->
              <template v-else-if="activeStep.num === 5">
                <rect x="110" y="24" width="100" height="22" rx="4" fill="#bfdbfe" stroke="#2563eb" />
                <text x="128" y="39" font-size="10" font-weight="700" fill="#1e3a8a">L4 · 46% (顶)</text>
                <rect x="92" y="52" width="136" height="22" rx="4" fill="#93c5fd" stroke="#2563eb" />
                <text x="126" y="67" font-size="10" font-weight="700" fill="#1e3a8a">L3 · 68%</text>
                <rect x="74" y="80" width="172" height="22" rx="4" fill="#60a5fa" stroke="#1d4ed8" />
                <text x="126" y="95" font-size="10" font-weight="700" fill="#ffffff">L2 · 88%</text>
                <rect x="56" y="108" width="208" height="22" rx="4" fill="#2563eb" stroke="#1e3a8a" />
                <text x="120" y="123" font-size="10" font-weight="700" fill="#ffffff">L1 · 100% (底)</text>
                <text x="58" y="152" font-size="10" fill="#334155">每层 30 mm × 4 层 = 120 mm · 上小下大</text>
              </template>
              <!-- Step 6: Nesting / Batch -->
              <template v-else-if="activeStep.num === 6">
                <rect x="20" y="24" width="280" height="110" rx="5" fill="#ffffff" stroke="#334155" stroke-width="2" />
                <rect x="30" y="34" width="76" height="44" rx="4" fill="#dbeafe" stroke="#2563eb" />
                <text x="48" y="60" font-size="10" font-weight="700" fill="#1e40af">T1-L1</text>
                <rect x="114" y="34" width="76" height="44" rx="4" fill="#dcfce7" stroke="#16a34a" />
                <text x="132" y="60" font-size="10" font-weight="700" fill="#166534">T2-L1</text>
                <rect x="30" y="86" width="160" height="38" rx="4" fill="#fef3c7" stroke="#d97706" />
                <text x="72" y="109" font-size="10" font-weight="700" fill="#92400e">T3-L1 · 零重叠校验</text>
                <rect x="200" y="34" width="90" height="90" rx="4" fill="#f1f5f9" stroke="#64748b" stroke-dasharray="5 3" />
                <text x="214" y="76" font-size="10" font-weight="600" fill="#475569">整块余料</text>
                <text x="216" y="92" font-size="9" fill="#64748b">≥ 200 mm</text>
                <text x="64" y="154" font-size="10" fill="#334155">同材同厚拼板 · 按包围盒占比分摊材料费</text>
              </template>
              <!-- Step 7 & 8: Box calc & Labels -->
              <template v-else-if="activeStep.num === 7 || activeStep.num === 8">
                <rect x="36" y="28" width="144" height="102" rx="6" fill="#fef3c7" stroke="#b45309" stroke-width="2" />
                <rect x="52" y="44" width="112" height="70" rx="4" fill="#ffffff" stroke="#d97706" stroke-dasharray="4 3" />
                <rect x="68" y="58" width="80" height="42" rx="4" fill="#dbeafe" stroke="#2563eb" />
                <text x="86" y="83" font-size="10" font-weight="700" fill="#1e40af">内衬</text>
                <rect x="198" y="32" width="94" height="94" rx="6" fill="#ffffff" stroke="#334155" />
                <rect x="208" y="44" width="36" height="36" fill="#0f172a" />
                <text x="250" y="58" font-size="9" font-weight="700" fill="#111827">QR</text>
                <text x="250" y="74" font-size="9" fill="var(--accent)">易碎 ↑</text>
                <text x="208" y="98" font-size="9" fill="#334155">210×164×130</text>
                <text x="208" y="114" font-size="9" fill="#334155">2.80 kg</text>
                <text x="42" y="152" font-size="10" fill="#334155">GB/T 23862 透明公式 · 矢量二维码标签 PDF</text>
              </template>
              <!-- Step 9: Crate loading 2D + 3D -->
              <template v-else-if="activeStep.num === 9">
                <!-- Isometric crate wireframe + colored boxes -->
                <polygon points="82,48 214,26 274,56 142,78" fill="#e2e8f0" opacity="0.4" stroke="#334155" stroke-width="1.5" />
                <polygon points="82,48 142,78 142,138 82,108" fill="#cbd5e1" opacity="0.3" stroke="#334155" stroke-width="1.5" />
                <polygon points="142,78 274,56 274,116 142,138" fill="#f1f5f9" opacity="0.35" stroke="#334155" stroke-width="1.5" />
                <rect x="108" y="88" width="54" height="34" rx="3" fill="#2563eb" opacity="0.85" />
                <text x="116" y="109" font-size="9" font-weight="700" fill="#ffffff">L1 重件</text>
                <rect x="170" y="82" width="60" height="38" rx="3" fill="#dc2626" opacity="0.85" />
                <text x="176" y="104" font-size="9" font-weight="700" fill="#ffffff">禁倒/禁压</text>
                <rect x="112" y="64" width="46" height="20" rx="3" fill="#16a34a" opacity="0.9" />
                <text x="118" y="78" font-size="8.5" font-weight="700" fill="#ffffff">L2 轻件</text>
                <circle cx="172" cy="96" r="5" fill="#facc15" stroke="#b91c1c" stroke-width="2" />
                <text x="48" y="156" font-size="10" fill="#334155">2D 分层俯视图 + 3D 可旋转立体视图 · 重心标记</text>
              </template>
              <!-- Step 10..13: Export / Trial / Finalize / Backup -->
              <template v-else>
                <rect x="24" y="34" width="62" height="86" rx="6" fill="#eff6ff" stroke="#2563eb" />
                <text x="36" y="80" font-size="10" font-weight="700" fill="#1e40af">作业单</text>
                <path d="M90 77 L104 77" stroke="#64748b" stroke-width="2" />
                <rect x="106" y="34" width="62" height="86" rx="6" fill="#fef3c7" stroke="#d97706" />
                <text x="118" y="80" font-size="10" font-weight="700" fill="#92400e">试装回写</text>
                <path d="M172 77 L186 77" stroke="#64748b" stroke-width="2" />
                <rect x="188" y="34" width="52" height="86" rx="6" fill="#dcfce7" stroke="#16a34a" />
                <text x="198" y="80" font-size="10" font-weight="700" fill="#166534">定稿锁</text>
                <path d="M244 77 L254 77" stroke="#64748b" stroke-width="2" />
                <rect x="256" y="34" width="44" height="86" rx="6" fill="#f3e8ff" stroke="#7e22ce" />
                <text x="266" y="80" font-size="10" font-weight="700" fill="#6b21a8">备份</text>
                <text x="58" y="150" font-size="10" fill="#334155">红黄灯门禁留痕 · SQLite + 照片 SHA-256 备份</text>
              </template>
            </svg>
          </div>

          <div class="detail-columns">
            <div class="info-block">
              <h4>本步目的</h4>
              <p>{{ activeStep.purpose }}</p>
            </div>
            <div class="info-block">
              <h4>软件入口位置</h4>
              <p class="entry-path">{{ activeStep.entryPath }}</p>
            </div>
            <div class="info-block">
              <h4>关键参数与操作要点</h4>
              <ul>
                <li v-for="(item, i) in activeStep.keyParams" :key="i">{{ item }}</li>
              </ul>
            </div>
            <div class="info-block warn-block">
              <h4>常见错误与排查</h4>
              <ul>
                <li v-for="(err, i) in activeStep.commonMistakes" :key="i">{{ err }}</li>
              </ul>
            </div>
          </div>
        </div>
      </section>

      <!-- 5 artifact type demo cases live comparison matrix -->
      <section class="overview-card" data-testid="guide-demo-cases-matrix">
        <div class="overview-head">
          <h3>5 大器物类型全流程演示案例（点击直达实际页面对照学习）</h3>
        </div>
        <div class="demo-cases-grid">
          <article
            v-for="item in DEMO_CASES"
            :key="item.code"
            class="demo-case-card"
            :data-testid="`guide-case-${item.code}`"
          >
            <div class="case-head">
              <span class="case-type-pill">{{ item.typeLabel }}</span>
              <span class="case-code">{{ item.code }}</span>
            </div>
            <strong class="case-title">{{ item.title }}</strong>
            <p class="case-highlight">{{ item.highlight }}</p>
            <div v-if="item.failureFixBadge" class="case-fix-badge">
              {{ item.failureFixBadge }}
            </div>
            <div class="case-actions">
              <button
                type="button"
                class="case-link-btn"
                @click="openDemoCase(item.code, { mode: 'design', viewTab: 'top' })"
              >
                取型/轮廓
              </button>
              <button
                type="button"
                class="case-link-btn"
                @click="openDemoCase(item.code, { mode: 'design', viewTab: 'preview3d' })"
              >
                近似 3D
              </button>
              <button
                type="button"
                class="case-link-btn"
                @click="openDemoCase(item.code, { mode: 'task', subTab: 'box' })"
              >
                箱体计算
              </button>
              <button
                type="button"
                class="case-link-btn"
                @click="openDemoCase(item.code, { mode: 'task', subTab: 'trials' })"
              >
                试装记录
              </button>
              <button
                type="button"
                class="case-link-btn case-link-audit"
                @click="openDemoCase(item.code, { mode: 'task', subTab: 'audit' })"
              >
                修正留痕
              </button>
            </div>
          </article>
        </div>
      </section>

      <!-- Quick reference table -->
      <section class="overview-card">
        <div class="overview-head">
          <h3>
            {{
              guideRoute === "scan"
                ? "三维扫描 6 步速查清单（可任选步骤直接跳转实操）"
                : "全流程 13 步速查清单（可任选步骤直接跳转实操）"
            }}
          </h3>
        </div>
        <div class="step-cards-grid">
          <article
            v-for="step in currentSteps"
            :key="`card-${step.id}`"
            :class="['mini-step-card', { active: step.id === activeStep.id }]"
            @click="activeStepId = step.id"
          >
            <div class="mini-head">
              <span class="mini-num">{{ step.num }}</span>
              <strong>{{ step.shortTitle }}</strong>
              <span class="mini-phase">{{ step.phase }}</span>
            </div>
            <p class="mini-purpose">{{ step.purpose }}</p>
            <div class="mini-entry">入口：{{ step.entryPath }}</div>
            <button
              type="button"
              class="mini-jump-btn"
              @click.stop="jumpToStep(step)"
            >
              {{ step.actionLabel }} →
            </button>
          </article>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.guide-page {
  width: 100%;
  max-width: var(--page-max-width);
  height: 100%;
  margin: 0 auto;
  overflow-y: auto;
  background: var(--bg-app);
  padding: 20px 24px 36px;
}

.guide-container {
  max-width: 1220px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.guide-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.guide-title {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 700;
  color: var(--text-primary);
}

.guide-sub {
  margin: var(--space-1) 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.guide-header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.demo-pill {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
}

.demo-pill.is-ready {
  background: var(--ok-soft);
  color: var(--ok);
}

.demo-pill.is-empty {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.guide-notice {
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  color: var(--info-strong);
  font-size: var(--text-sm);
}

.guide-route-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.guide-route-switch {
  display: inline-grid;
  grid-template-columns: repeat(2, minmax(150px, auto));
  gap: 4px;
  padding: 3px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  border: 1px solid var(--border);
}

.guide-route-btn {
  appearance: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 32px;
  padding: 0 14px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--text-sm);
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
}

.guide-route-btn:hover:not(.active) {
  color: var(--text-primary);
}

.guide-route-btn.active {
  background: var(--bg-surface);
  color: var(--accent);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.guide-route-note {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.flow-rail {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-xs);
}

.flow-chip {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  color: var(--text-primary);
  border-radius: var(--radius-pill);
  padding: 6px 11px;
  font-size: var(--text-sm);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.flow-chip:hover {
  border-color: var(--accent);
}

.flow-chip.active {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.chip-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--border);
  font-size: var(--text-xs);
  font-weight: 700;
}

.flow-chip.active .chip-num {
  background: var(--accent-active);
  color: var(--text-on-accent);
}

.spotlight-card,
.overview-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-5);
  box-shadow: var(--shadow-xs);
}

.spotlight-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
}

.spotlight-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.step-badge {
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 12px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
}

.phase-badge {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 999px;
}

.hint-badge {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  font-size: var(--text-xs);
  padding: 2px 8px;
  border-radius: var(--radius-pill);
}

.spotlight-title {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 700;
}

.spotlight-nav {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.spotlight-body {
  display: grid;
  grid-template-columns: 320px 1fr;
  gap: 20px;
  margin-top: 16px;
  align-items: start;
}

@media (max-width: 900px) {
  .spotlight-body {
    grid-template-columns: 1fr;
  }
}

.diagram-box {
  width: 100%;
}

.step-svg {
  width: 100%;
  height: auto;
  display: block;
}

.detail-columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

@media (max-width: 820px) {
  .detail-columns {
    grid-template-columns: 1fr;
  }
}

.info-block {
  padding: var(--space-4);
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  border: 1px solid var(--border);
}

.info-block h4 {
  margin: 0 0 var(--space-2);
  font-size: var(--text-base);
  font-weight: 700;
  color: var(--text-primary);
}

.info-block p {
  margin: 0;
  font-size: var(--text-base);
  line-height: var(--leading-relaxed);
  color: var(--text-primary);
}

.entry-path {
  font-weight: 600;
  color: var(--accent) !important;
}

.info-block ul {
  margin: 0;
  padding-left: 18px;
  font-size: var(--text-base);
  line-height: var(--leading-relaxed);
  color: var(--text-primary);
}

.info-block li + li {
  margin-top: 4px;
}

.warn-block {
  background: var(--warn-soft);
  border-color: var(--warn-border);
}

.warn-block h4 {
  color: var(--warn-strong);
}

.overview-head h3 {
  margin: 0 0 12px;
  font-size: 15px;
  font-weight: 700;
}

.step-cards-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}

.mini-step-card {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  display: flex;
  flex-direction: column;
  gap: 8px;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.mini-step-card:hover,
.mini-step-card.active {
  border-color: var(--accent);
  background: var(--bg-surface);
  box-shadow: var(--shadow-xs);
}

.mini-head {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.mini-num {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--accent);
  color: var(--text-on-accent);
  font-size: var(--text-xs);
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.mini-phase {
  margin-left: auto;
  font-size: 11px;
  color: var(--text-secondary);
}

.mini-purpose {
  margin: 0;
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  color: var(--text-secondary);
  flex: 1;
}

.mini-entry {
  font-size: var(--text-sm);
  color: var(--text-primary);
  font-weight: 500;
}

.mini-jump-btn {
  align-self: flex-start;
  margin-top: var(--space-2);
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--accent);
  border-radius: var(--radius-sm);
  padding: 6px 12px;
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
}

.mini-jump-btn:hover {
  background: var(--accent-soft);
  border-color: var(--accent);
}

.btn-primary,
.btn-secondary {
  appearance: none;
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 16px;
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.btn-primary {
  background: var(--accent);
  color: var(--text-on-accent);
  border: 1px solid var(--accent);
}

.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
}

.btn-secondary {
  background: var(--bg-surface);
  color: var(--text-primary);
  border: 1px solid var(--border);
}

.btn-secondary:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.btn-secondary:disabled {
  opacity: 0.45;
  cursor: default;
}

.demo-cases-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(225px, 1fr));
  gap: var(--space-3);
}

.demo-case-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 14px;
  background: var(--bg-app);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.case-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.case-type-pill {
  font-size: var(--text-xs);
  font-weight: 700;
  padding: 2px 9px;
  border-radius: var(--radius-pill);
  background: var(--accent-soft);
  color: var(--accent);
}

.case-code {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.case-title {
  font-size: var(--text-base);
  color: var(--text-primary);
}

.case-highlight {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.5;
}

.case-fix-badge {
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 5px 9px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
}

.case-actions {
  margin-top: auto;
  padding-top: var(--space-2);
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.case-link-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  border-radius: var(--radius-sm);
  padding: 5px 9px;
  font-size: var(--text-xs);
  cursor: pointer;
}

.case-link-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.case-link-audit {
  border-color: var(--warn-border);
  background: var(--warn-soft);
  color: var(--warn-strong);
}
</style>
