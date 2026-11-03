import { useId, useState } from "react";
import "./workflow-guide.css";

export const workspaceTools = [
  { label: "开始与交付", tools: [["start", "今天做什么"], ["plan-map", "创作导图"], ["relations", "人物关系草图"], ["listen", "听书校稿"], ["submission", "整理投稿"], ["market", "选题与多书对照"], ["design", "封面与海报"]] },
  {
    label: "写故事",
    tools: [
      ["write", "写正文"],
      ["run", "AI 帮我写"],
      ["workshop", "设计剧情"],
      ["book-copy", "书名与简介"],
    ],
  },
  {
    label: "整理设定与资料",
    tools: [
      ["world", "人物与世界"],
      ["memory", "故事记忆"],
      ["atlas", "地图与日期"],
      ["research", "导入与拆书"],
      ["world-exchange", "导入导出设定"],
    ],
  },
  {
    label: "润色与检查",
    tools: [
      ["refine", "润色文章"],
      ["longform", "批量润色"],
      ["detection", "检测报告"],
    ],
  },
  {
    label: "设置与更多工具",
    tools: [
      ["preferences", "我的写作习惯"],
      ["writing-rules", "写作要求"],
      ["backup", "备份与恢复"],
      ["evaluation", "比较修改效果"],
      ["longform-evaluation", "长篇效果测试"],
    ],
  },
] as const;
export type StudioTab = (typeof workspaceTools)[number]["tools"][number][0];

type Guide = { purpose: string; steps: [string, string, string]; tip: string };
const guides: Record<StudioTab | "planning", Guide> = {
  relations: { purpose: "画出构思中的人物关系。", steps: ["添加人物，或导入已有角色名称。", "选择两个人物，填写关系并连线。", "调整位置后保存草图。"], tip: "草图不会自动写入正文或正式故事记忆。" },
  start: { purpose: "按今天的目标选择入口。", steps: ["选择今天想完成的事。", "沿上方步骤逐项处理。", "结果由你确认，随时可以换一个目标。"], tip: "这些步骤是导航，不会自动生成或花费额度。" },
  "plan-map": { purpose: "查看已有大纲和章纲。", steps: ["选择一个大纲版本，点开故事段落。", "查看章节和场景卡片。", "需要修改时去规划室。"], tip: "备选大纲会标明未选用。" },
  listen: { purpose: "边听边记下需要修改的地方。", steps: ["在左侧选择要校稿的章节。", "播放并标记不顺的段落。", "保存标记，再回正文修改。"], tip: "只使用本机语音，退出页面会停止。" },
  submission: { purpose: "整理所选正式稿的副本。", steps: ["选择首尾章节。", "查看排版及附带资料。", "保存到资料柜。"], tip: "没有正式稿的章节不会悄悄跳过。" },
  market: { purpose: "核对榜单、比较参考书。", steps: ["录入有来源和日期的榜单，或添加参考书。", "写下值得借鉴的写法与本作差异。", "保存后带入剧情工坊设计。"], tip: "公开书目不等于已核实的榜次。" },
  design: { purpose: "生成自己的封面和海报。", steps: ["填写书名，选择配色和尺寸。", "按需加入简介和背景图。", "预览后保存图片到资料柜。"], tip: "本机模板排版，不消耗模型额度。" },
  write: {
    purpose: "在这里写一章正文，保存后再决定是否作为正式稿。",
    steps: [
      "在左侧选一章，或点“新建章节”。",
      "点“开始写／修改这一章”，写完保存草稿。",
      "读一遍，满意后确认为正式稿。",
    ],
    tip: "草稿是正在修改的内容，正式稿是你确认使用的内容。AI 不会替你决定采用哪一份。",
  },
  run: {
    purpose: "告诉 AI 这一幕要发生什么，让它写一份供你挑选和修改的正文。",
    steps: [
      "选一章，写下这一幕要发生什么。",
      "选 AI，检查发送内容和使用上限，再生成。",
      "保存满意的结果，回“写正文”确认使用。",
    ],
    tip: "没有连接 AI 时仍能自己写。请回首页的“AI 设置”连接服务；生成可能产生费用，以服务商账单为准。",
  },
  workshop: {
    purpose: "想清楚接下来发生什么。可以设计日常、关系变化、冒险或副本。",
    steps: [
      "用一句话写下接下来想发生的事。",
      "自己填方案，或点“让 AI 帮我设计”。",
      "保存并检查影响，满意后加入大纲。",
    ],
    tip: "保存方案只是留下一种想法；加入大纲才表示打算这样写。两者都不会改动已有正文。",
  },
  "book-copy": {
    purpose: "为自己的故事起书名、写简介，让读者看到矛盾和情绪。",
    steps: [
      "选书名或简介，写清主角的目标与阻碍。",
      "自己写一版，或让 AI 生成。",
      "保存并比较，确认选用喜欢的一版。",
    ],
    tip: "书名不能包含具体数量。危机与破局只是简介的一种写法，不要求所有书套同一个模板。",
  },
  world: {
    purpose: "记下人物、地点和世界规则，分清作者知道的事与角色知道的事。",
    steps: [
      "点“新资料卡”，记下人物或世界设定。",
      "按需补充秘密和出现时间。",
      "保存并检查影响，再确认采用。",
    ],
    tip: "例如“主角其实是王子”可设为作者秘密，只在角色发现身份时添加相应的知情记录。",
  },
  memory: {
    purpose: "查看已写过的人物关系、事件和伏笔，避免后文忘记前文。",
    steps: [
      "确认章节正文后，让 AI 整理故事记忆。",
      "对照原文，修改不准确的记录。",
      "确认更新，后续生成才会使用。",
    ],
    tip: "人物设定不等于事情已经发生。这里的事件应能在正文里找到依据；不确定的内容留待确认。",
  },
  atlas: {
    purpose: "摆放地点、记录路线和故事日期，方便查看人物去了哪里。",
    steps: [
      "先在“人物与世界”添加并采用地点。",
      "搜索地点放到地图，拖动图钉调整位置。",
      "按需填日期，检查修改影响并保存。",
    ],
    tip: "图钉远近只表示画面布局，不会自动算成真实路程。日期不确定可以留空，先用文字记下来。",
  },
  research: {
    purpose: "导入有权使用的小说资料，拆出大纲、章节细节和可学习的写法。",
    steps: [
      "选本地文件，或从下载工具导入资料。",
      "选章节范围，再拆大纲或分析写法。",
      "对照原文检查结果，再决定如何借鉴。",
    ],
    tip: "缺失的章节不会自动补写。只有你明确允许时，资料才会发送给 AI；导入本身不代表授权上传。",
  },
  "world-exchange": {
    purpose: "把其他工具里的设定带进来，或把自己的设定保存成可再次编辑的文件。",
    steps: [
      "选择设定文件，填写来源名称，再预览。",
      "检查冲突，选择要保留的内容。",
      "导入后到“人物与世界”确认采用。",
    ],
    tip: "支持的设定文件以 .json 结尾，不用自己写代码。资料包只含设定和地图，不等于整本小说备份。",
  },
  refine: {
    purpose: "保留原稿，尝试让一篇文章更顺、更符合你想要的情绪。",
    steps: [
      "选要改的文字，写下哪里需要改善。",
      "选润色方式，检查发送内容后开始。",
      "对照原文，只接受满意的改动。",
    ],
    tip: "检测分数只是参考，不能保证平台结果或读者评价。先看是否保留本意、人物性格和情绪。",
  },
  longform: {
    purpose: "分批润色多个章节，避免一次改得太多难以检查。",
    steps: [
      "先选少量章节，写下修改目标。",
      "检查处理顺序与使用上限，再开始。",
      "逐章检查，满意后再应用。",
    ],
    tip: "建议先润色一章，确认风格满意后再批量处理。批量结果也需要你逐项决定是否采用。",
  },
  detection: {
    purpose: "保存检测报告，并注明报告检查的是哪一份稿件。",
    steps: [
      "导入报告，或填写检测结果。",
      "选对应稿件，核对分数含义。",
      "保存后，比较修改前后的同类结果。",
    ],
    tip: "不同网站的分数可能无法直接比较。墨境不会把导入报告当作自己完成了一次在线检测。",
  },
  preferences: {
    purpose: "告诉 AI 你偏好的语气、节奏和写法。",
    steps: [
      "写下喜欢的风格和不想要的表达。",
      "保存为你的写作习惯。",
      "生成或润色前选用，看看效果。",
    ],
    tip: "可以从一句话开始，例如“对白简洁，情绪通过行动表现”。这与故事的硬性设定分开保存。",
  },
  "writing-rules": {
    purpose: "设定这本书必须遵守的写作要求。",
    steps: [
      "选题材和人称，写下这本书的要求。",
      "按需启用适合题材的规则。",
      "保存后，在生成时选择使用。",
    ],
    tip: "书名、简介、正文的要求分别生效。更新要求不会自动重写已经保存的文章。",
  },
  backup: {
    purpose: "把全部作品和资料留一份完整备份，换电脑或出问题时可以恢复。",
    steps: [
      "选一个存放备份的文件夹。",
      "创建备份，等页面提示完成。",
      "恢复到新文件夹，检查通过后打开。",
    ],
    tip: "单独导出一章、地图图片或设定包都不是完整备份。恢复到新文件夹能保留当前资料。",
  },
  evaluation: {
    purpose: "认真比较不同修改方法的效果。这是可选工具，不影响正常写作。",
    steps: [
      "选一份原稿，写下比较标准。",
      "保存不同修改结果，按相同标准比较。",
      "记下更喜欢哪版，以及理由。",
    ],
    tip: "暂时不做对比测试可以直接去“润色文章”。不会因为没做测试而阻止写作。",
  },
  "longform-evaluation": {
    purpose: "测试长篇处理的准确性和稳定性。适合熟悉基本功能后使用。",
    steps: [
      "准备有权使用的长篇资料和检查标准。",
      "用独立副本测试，记录结果和花费。",
      "核对原文与结果，再填写评价。",
    ],
    tip: "这不是开始写书的必经步骤。页面中的高级数据用于严格比较，可以暂时跳过。",
  },
  planning: {
    purpose: "从一个想法开始，把全书大纲逐步拆成每章要写的内容。",
    steps: [
      "写下主角的目标、阻碍和故事走向。",
      "按需补充分卷与章纲，不必一次填完。",
      "保存并选用，再去创作室写正文。",
    ],
    tip: "大纲说明全书怎么发展；细纲说明每章具体发生什么。修改会另存版本，不会覆盖旧大纲。",
  },
};

export default function WorkflowGuide({
  page,
}: {
  page: StudioTab | "planning";
}) {
  const [expanded, setExpanded] = useState(false);
  const stepsId = useId();
  const guide = guides[page];
  return (
    <section className="workflow-guide" aria-label="本页使用指引">
      <div className="workflow-guide-heading">
        <p>
          <span className="workflow-guide-label">从这里开始</span>
          {guide.steps[0]}
        </p>
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={stepsId}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "收起" : "看步骤"}
        </button>
      </div>
      <div id={stepsId} hidden={!expanded}>
        <ol>
          {guide.steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        <details className="workflow-guide-more">
          <summary>了解更多</summary>
          <p className="workflow-guide-tip">
            {guide.purpose} {guide.tip}
          </p>
        </details>
      </div>
    </section>
  );
}
