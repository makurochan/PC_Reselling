// 金额、状态、颜色的展示辅助。所有文案走 i18n，这里只管数值格式和颜色。

// 状态色：一个状态一个固定颜色，列表里的标签、概览页的图共用这一份，改色只改这里。
// 不用 el-tag 的 type：type 只有五种，用 type 会把「回国中 / 已寄出」挤成同一类颜色，
// 而这几步之间的区别恰恰是最需要一眼看出来的。
//
// 取值的两条规则，加状态时照着挑：
//   1. 红与绿是语义色，只有「测试不通过」和「已打款」能用——列表里扫一眼就分得出
//      「出事的」和「钱到手的」，别的状态染了绿就没这个效果了。
//   2. 「等人动手」的用暖色（已打包金：等交快递；已寄出橙：等买家打款），「只是在路上」的用冷色
//      （测试通过蓝 / 回国中紫）。
export const STATUS_COLOR = {
  purchased: '#5a6a88',
  test_passed: '#3987e5',
  test_failed: '#d03b3b',
  returning: '#7c5cff',
  packed: '#c9a227',
  shipped: '#d95926',
  paid: '#008300'
}

// 流程走完的状态：不用填售价也算处理完了（售价空着的已打款就是原来的「自用」），
// 不标红「未出售」、不给预计利润。与后端 cards.DONE_STATUSES 一致
export const DONE_STATUSES = new Set(['paid'])

// 走到这些状态说明货已经出手了。与后端 cards.SOLD_STATUSES 一致
export const SOLD_STATUSES = new Set(['packed', 'shipped', 'paid'])

export function statusColor(status) {
  return STATUS_COLOR[status] || STATUS_COLOR.purchased
}

// 部件类型色。一台整机展开来是十来行，光靠文字扫不出哪行是显卡、哪行是内存，
// 给每种部件一个固定颜色就能一眼分出来。
//
// 与状态色是**两套**，刻意不共用：状态是流程（走到哪一步了），类型是分类（这是个什么
// 东西），同色会让人以为两者有关系。挑色只有两条讲究：
//   1. 「显卡」用的就是列表里顶层「显卡」行那个蓝（Element 的 primary）——同一样东西，
//      在哪一层都该是同一个颜色；
//   2. 常见的那几件（CPU / 显卡 / 内存 / 硬盘）色相拉开，散热 / 机箱 / 其他这类少见的
//      用灰调收着，别跟主角抢眼。
export const PART_TYPE_COLOR = {
  cpu: '#38bdf8',
  gpu: '#409eff',
  ram: '#a78bfa',
  disk: '#34d399',
  motherboard: '#f472b6',
  psu: '#fbbf24',
  cooler: '#2dd4bf',
  case: '#d08c60',
  other: '#94a3b8'
}

export function partTypeColor(type) {
  return PART_TYPE_COLOR[type] || PART_TYPE_COLOR.other
}

// 状态在流程里的先后，用于按流程排序而不是字母序
export const STATUS_ORDER = [
  'purchased', 'test_passed', 'test_failed', 'returning', 'packed', 'shipped', 'paid'
]

// 今天的日期（YYYY-MM-DD），按**本地**时区。别用 toISOString().slice(0, 10)：那是 UTC，
// 东八区 / 东九区早上八九点之前会拿到昨天
export function todayIso() {
  const d = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

// 日元与人民币的符号本来都是 ¥，只靠半角 / 全角区分，列表里两种金额挨着摆时根本看不出
// 哪个是哪个——¥50,000 会被读成卖了五万人民币。所以日元一律写成 JP¥。
export function currencySymbol(code) {
  return code === 'JPY' ? 'JP¥' : '￥'
}

// 金额格式化：日元不留小数（日元没有分），人民币两位小数。
export function formatMoney(amount, currency = 'CNY') {
  if (amount === null || amount === undefined || amount === '') return '—'
  const num = Number(amount)
  if (Number.isNaN(num)) return '—'
  const digits = currency === 'JPY' ? 0 : 2
  const symbol = currencySymbol(currency)
  return symbol + num.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

// 统计卡用：完整金额、取整到元（日元本来就没有小数）。统计卡看的是总账，角分没人读，
// 但按「万」取整又会把 ¥-164,672 和 ¥-155,000 都写成 ¥-16万，看不出差别
export function wholeMoney(amount, currency = 'CNY') {
  if (amount === null || amount === undefined || amount === '') return '—'
  const num = Number(amount)
  if (Number.isNaN(num)) return '—'
  return currencySymbol(currency) + Math.round(num).toLocaleString()
}

// 人民币专用，概览页大量用
export function cny(amount) {
  return formatMoney(amount, 'CNY')
}

// 日元专用。列表里成本会人民币、日元各显示一次——货是在日本买的，对着日站的
// 成交价复核时看日元才顺手
export function jpy(amount) {
  return formatMoney(amount, 'JPY')
}

// 汇率的计价单位：多少人民币兑 RATE_UNIT 日元（约 4.32），与银行牌价的写法一致。
// 后端 backend/src/fx/service.py 里也有一个 RATE_UNIT，两边必须一样；日元金额折人民币
// 一律是 × rate ÷ RATE_UNIT。
export const RATE_UNIT = 100

export function formatRate(rate) {
  if (rate === null || rate === undefined) return '—'
  return Number(rate).toFixed(4)
}

// 反向口径（1 人民币 = 多少日元），只拿来给人做常识校验：4.3169 对不对不好说，
// 23.16 一眼就知道。永远不参与计算。
export function inverseRate(rate) {
  const num = Number(rate)
  if (!num || Number.isNaN(num)) return null
  return (RATE_UNIT / num).toFixed(4)
}

// 利润着色：正绿负红，0 和缺失用默认色
export function profitClass(value) {
  if (value === null || value === undefined) return ''
  if (value > 0) return 'pcr-profit'
  if (value < 0) return 'pcr-loss'
  return ''
}

export function firstImage(media) {
  if (!Array.isArray(media)) return null
  return media.find((m) => m.kind === 'image') || media[0] || null
}
