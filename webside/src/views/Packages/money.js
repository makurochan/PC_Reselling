// 包裹回款页几个组件共用的小算式。只在这一页用，所以放在页面目录里而不是 utils

export const cardName = (c) => [c.brand, c.model].filter(Boolean).join(' ')

// 卡上能查到的价值合计；一张都查不到时是 null（显示「—」），不当 0
export function cardsValue(cards) {
  const known = cards.filter((c) => c.value != null)
  return known.length ? Math.round(known.reduce((s, c) => s + c.value, 0) * 100) / 100 : null
}

// 列表上的价值：存了就用存的（可能是手改过的报关价），没存的按卡合计。
// 后端对账（paybacks_api._package_amount）取的是同一个数
export const shownValue = (row) => row.value_cny ?? cardsValue(row.cards)

// 对账表里的单价：照原来手记表格的写法，不带货币符号、整数不留小数，一列看下去才不挤
export function plain(amount) {
  if (amount === null || amount === undefined || amount === '') return '—'
  return Number(amount).toLocaleString(undefined, { maximumFractionDigits: 2 })
}

// 包裹发出去没有：填了快递单号就算。没发的在「已打包」标签页，发了的进回款对账，
// 与后端 packages_api._package_stage 同一个口径
export const isSent = (pkg) => Boolean(pkg.tracking_no)

// 包裹里的卡按型号合并成「单价 × 数量」，与后端 paybacks_api._model_groups 同一个形状：
// 同型号单价不一样时 unit_price 为 null、prices 列出各价，不取平均
export function modelGroups(cards) {
  const groups = new Map()
  for (const c of cards || []) {
    const key = (c.model || '').trim()
    if (!groups.has(key)) groups.set(key, { model: key || null, qty: 0, values: [] })
    const g = groups.get(key)
    g.qty += 1
    g.values.push(c.value ?? null)
  }
  return [...groups.values()].map((g) => {
    const known = [...new Set(g.values.filter((v) => v != null))].sort((a, b) => a - b)
    const uniform = known.length === 1 && !g.values.includes(null)
    return {
      model: g.model,
      qty: g.qty,
      unit_price: uniform ? known[0] : null,
      prices: known,
      missing: g.values.filter((v) => v == null).length
    }
  })
}

// 单价格子：同型号单价不一样时把几个价都列出来，不取平均；有卡连价都没有的打个问号
export function unitText(g) {
  const base = g.unit_price != null ? plain(g.unit_price) : g.prices.map(plain).join(' / ')
  return (base || '') + (g.missing ? ' ?' : '')
}

// 卡号四位一组显示（库里存的是去掉空格的整串）
export const groupCardNo = (no) => String(no || '').replace(/(.{4})(?=.)/g, '$1 ')
