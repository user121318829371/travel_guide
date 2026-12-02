/**
 * 日期/时间本地化工具：按当前 i18n locale 输出。
 * 中文保持原有手工格式（如「11月10日 · 周一」），英文走 Intl（如「Nov 10 · Mon」）。
 */

const WEEKDAY_ZH = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function parseIso(iso: string): Date {
  return new Date(`${iso}T00:00:00`)
}

/** 「11月10日 · 周一」/「Nov 10 · Mon」，用于行程页/分享页/导出稿的天标题。 */
export function formatDayDate(iso: string, locale: string): string {
  const date = parseIso(iso)
  if (locale === 'zh-CN') {
    const [, month, day] = iso.split('-')
    return `${Number(month)}月${Number(day)}日 · ${WEEKDAY_ZH[date.getDay()]}`
  }
  const md = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' }).format(date)
  const wd = new Intl.DateTimeFormat('en-US', { weekday: 'short' }).format(date)
  return `${md} · ${wd}`
}

/** 「11月10日 周一」/「Nov 10 Mon」，用于 DayTabs 标签（无间隔点）。 */
export function formatDayTab(iso: string, locale: string): string {
  const date = parseIso(iso)
  if (locale === 'zh-CN') {
    const [, month, day] = iso.split('-')
    return `${Number(month)}月${Number(day)}日 ${WEEKDAY_ZH[date.getDay()]}`
  }
  const md = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' }).format(date)
  const wd = new Intl.DateTimeFormat('en-US', { weekday: 'short' }).format(date)
  return `${md} ${wd}`
}

/** 历史列表区间：「11月10日 → 11月12日 · 3 天」/「Nov 10 → Nov 12 · 3 days」。 */
export function formatRangeLabel(
  startIso: string,
  endIso: string,
  days: number,
  locale: string,
): string {
  if (locale === 'zh-CN') {
    const start = startIso.slice(5).replace('-', '月')
    const end = endIso.slice(5).replace('-', '月')
    return `${start}日 → ${end}日 · ${days} 天`
  }
  const start = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' }).format(
    parseIso(startIso),
  )
  const end = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' }).format(
    parseIso(endIso),
  )
  return `${start} → ${end} · ${days} days`
}

/** ISO8601 → 本地 HH:mm:ss（快照时间）。 */
export function formatSnapshotTime(iso: string, locale: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleTimeString(locale === 'zh-CN' ? 'zh-CN' : 'en-US', { hour12: false })
}
