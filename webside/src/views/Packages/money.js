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

// 卡号四位一组显示（库里存的是去掉空格的整串）
export const groupCardNo = (no) => String(no || '').replace(/(.{4})(?=.)/g, '$1 ')
