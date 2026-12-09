'use client'

import { useEffect, useState } from 'react'
import { BarChart3, BriefcaseBusiness, Coins, Copy, CreditCard, Info, Link2, Network, Percent, RefreshCw, Repeat2, ShoppingCart, Users, Wallet } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { executeMiniAppAction, fetchPartnerOverview, type PartnerDetail, type PartnerPeriod, type PartnerQuery } from '@/lib/api'
import { webReferralFromPlatformLink } from '@/lib/web-public-links'

type Overview = Awaited<ReturnType<typeof fetchPartnerOverview>>
type Section = 'overview' | 'referrals' | 'repeats' | 'withdrawals' | 'rules'
const sections = [
  { id: 'overview', label: 'Обзор', icon: BarChart3 },
  { id: 'referrals', label: 'Рефералы', icon: Users },
  { id: 'repeats', label: 'Повторы', icon: Repeat2 },
  { id: 'withdrawals', label: 'Выплаты', icon: CreditCard },
  { id: 'rules', label: 'Правила', icon: Info },
] as const
const periods: { id: PartnerPeriod; label: string }[] = [
  { id: 'today', label: 'Сегодня' }, { id: 'week', label: 'Неделя' },
  { id: 'month', label: 'Месяц' }, { id: 'all', label: 'Всё время' },
]
const initialQuery: PartnerQuery = { dashboard: true, detail: 'team', period: 'all', level: 1, offset: 0, search: '' }
const money = (value?: number | null) => typeof value === 'number' && Number.isFinite(value)
  ? new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB', maximumFractionDigits: 2 }).format(value) : '—'
const count = (value?: number) => typeof value === 'number' ? value.toLocaleString('ru-RU') : '—'
const stamp = (value?: string | null) => {
  const d = value ? new Date(value) : null
  return d && Number.isFinite(d.getTime()) ? new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/Moscow' }).format(d) : 'Не зафиксирована'
}
const statusLabels: Record<string, string> = { requested: 'На рассмотрении', completed: 'Выплачено', approved: 'Одобрено', cancelled: 'Отменено' }
const panel = 'min-w-0 rounded-[1.4rem] border border-gold/20 bg-card/60 p-4 sm:p-5'
const activeClass = (active: boolean) => 'min-h-10 rounded-full border px-3 py-2 text-sm font-medium whitespace-nowrap transition-colors focus-visible:outline focus-visible:outline-gold ' + (active ? 'border-gold/50 bg-gold text-primary-foreground' : 'border-border/65 bg-secondary/30 text-foreground hover:bg-secondary/60')

/** Full-page cabinet using only the authenticated existing partner API. */
export function PartnerTab() {
  const [section, setSection] = useState<Section>('overview')
  const [query, setQuery] = useState<PartnerQuery>(initialQuery)
  const [snapshot, setSnapshot] = useState<Overview | null>(null)
  const [loadedQuery, setLoadedQuery] = useState<PartnerQuery | null>(null)
  const [revision, setRevision] = useState(0)
  const [loadedRevision, setLoadedRevision] = useState(-1)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [sending, setSending] = useState(false)
  const loading = loadedQuery !== query || loadedRevision !== revision
  const data = snapshot?.dashboard
  const selected = data?.periods[query.period]
  const referralLink = webReferralFromPlatformLink(snapshot?.referral_link || '')
  const stale = Boolean(error) || loading

  useEffect(() => {
    const controller = new AbortController()
    void fetchPartnerOverview(query, controller.signal).then(result => {
      if (controller.signal.aborted) return
      if (!result.dashboard) throw new Error('Расширенная статистика пока недоступна')
      setSnapshot(result)
      setLoadedQuery(query)
      setLoadedRevision(revision)
      setError('')
    }).catch(cause => {
      if (controller.signal.aborted) return
      setError(cause instanceof Error ? cause.message : 'Не удалось получить статистику')
      setLoadedQuery(query)
      setLoadedRevision(revision)
    })
    return () => controller.abort()
  }, [query, revision])

  function navigate(next: Section) {
    setSection(next)
    if (next === 'rules') return
    const detail: PartnerDetail = next === 'overview' || next === 'referrals' ? 'team' : next
    setQuery(current => ({ ...current, detail, offset: 0 }))
  }
  function update(patch: Partial<PartnerQuery>) {
    setQuery(current => ({ ...current, offset: 0, ...patch }))
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(referralLink)
      toast.success('Ссылка скопирована')
    } catch { toast.error('Не удалось скопировать ссылку') }
  }
  async function payout() {
    if (stale || sending || !data || data.available_rub < data.minimum_withdrawal_rub) return
    setSending(true)
    try {
      await executeMiniAppAction('show_partner')
      toast.success('Меню вывода отправлено в Telegram')
    } catch (cause) {
      toast.error(cause instanceof Error ? cause.message : 'Откройте партнёрское меню в Telegram')
    } finally { setSending(false) }
  }
  const payoutButton = <Button disabled={stale || sending || !data || data.available_rub < data.minimum_withdrawal_rub} onClick={() => void payout()} className="mt-4 h-11 w-full rounded-full bg-gold text-primary-foreground hover:bg-gold/90"><Wallet className="mr-2 size-4"/>Вывести средства</Button>
  const periodControl = <div className="flex flex-wrap gap-1 rounded-2xl bg-secondary/40 p-1" aria-label="Период статистики">
    {periods.map(p => <button key={p.id} type="button" aria-pressed={query.period === p.id} className={activeClass(query.period === p.id) + ' flex-1'} onClick={() => update({ period: p.id })}>{p.label}</button>)}
  </div>
  const balance = <section className={panel}><h3 className="flex items-center gap-2 font-semibold"><Wallet className="size-5 text-gold"/>Мой баланс</h3>
    <p className="mt-3 text-xs text-muted-foreground">Доступно к выводу</p><p className="mt-1 break-words text-3xl font-semibold tabular-nums">{money(data?.available_rub)}</p>
    <div className="mt-3 grid grid-cols-2 gap-3 text-xs text-muted-foreground"><div>В обработке<p className="mt-1 text-sm text-foreground">{money(data?.pending_rub)}</p></div><div>Выплачено<p className="mt-1 text-sm text-foreground">{money(data?.withdrawn_rub)}</p></div></div>
    {payoutButton}<p className="mt-2 text-xs text-muted-foreground">Минимальная заявка: {money(data?.minimum_withdrawal_rub)}. Оформление в Telegram.</p>
  </section>
  const conditions = <section className={panel}><h3 className="flex items-center gap-2 font-semibold"><Percent className="size-5 text-gold"/>Мои условия</h3>
    <div className="mt-4 space-y-3 text-sm"><div className="flex items-center justify-between gap-2"><span>С покупок 1 уровня:</span><strong className="text-xl text-gold">{typeof snapshot?.percent === 'number' ? snapshot.percent + '%' : '—'}</strong></div>
    <div className="flex items-center justify-between gap-2"><span>С покупок 2 уровня:</span><strong className="text-xl text-gold">{typeof snapshot?.level2_percent === 'number' ? snapshot.level2_percent + '%' : '—'}</strong></div></div>
    {snapshot?.level2_has_branch_overrides && <p className="mt-3 text-xs text-muted-foreground">Для отдельных веток действуют индивидуальные ставки.</p>}
    <p className="mt-3 text-xs text-muted-foreground">Действующие ставки. Исторические начисления рассчитывались по условиям платежа.</p>
  </section>
  return <section aria-label="Полноценный партнёрский кабинет" className="min-w-0 space-y-4 px-3 pb-8 pt-4 sm:px-5 lg:px-6">
    <header className="flex items-start gap-3">
      <div className="grid size-12 shrink-0 place-items-center rounded-2xl border border-gold/30 bg-gold/10"><BriefcaseBusiness className="size-6 text-gold"/></div>
      <div className="min-w-0 flex-1"><h1 className="font-serif text-2xl font-semibold leading-tight sm:text-4xl">Партнёрская программа</h1><p className="mt-1 text-sm leading-5 text-muted-foreground">Зарабатывайте, приглашая новых пользователей и получая процент с покупок и повторов.</p></div>
      <Button variant="outline" aria-label="Обновить кабинет" className="shrink-0 rounded-xl" onClick={() => setRevision(x => x + 1)} disabled={loading}><RefreshCw className="size-4"/></Button>
    </header>
    <div className="grid min-w-0 gap-4 lg:grid-cols-[10.5rem_minmax(0,1fr)]">
      <nav aria-label="Разделы партнёрского кабинета" className="flex min-w-0 flex-wrap gap-2 lg:sticky lg:top-4 lg:h-fit lg:flex-col lg:rounded-2xl lg:border lg:border-gold/20 lg:bg-card/70 lg:p-3">
        {sections.map(({id,label,icon: Icon}) => <button key={id} type="button" aria-pressed={section === id} onClick={() => navigate(id)} className={activeClass(section === id) + ' flex items-center justify-center gap-2 lg:justify-start'}><Icon className="size-4 shrink-0"/>{label}</button>)}
      </nav>
      <div className="min-w-0 space-y-4" aria-busy={loading}>
        {error && <div role="alert" className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-sm">{error}{snapshot && ' · Показаны последние загруженные данные.'}<Button variant="outline" className="ml-2" onClick={() => setRevision(x => x + 1)}>Повторить</Button></div>}
        {loading && <p role="status" className="text-xs text-muted-foreground">Обновляем статистику…</p>}
        {data && (!data.ledger_totals_match || data.history_coverage?.status === 'incomplete') && <p role="status" className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs">Покупки включают подтверждённую историю обеих линий. Доход показан по сохранённым начислениям; для части старых покупок запись комиссии отсутствует. Доступный баланс не пересчитывается.</p>}
        {section === 'overview' && <>
          <section className={panel}>
            <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="flex items-center gap-2 font-serif text-2xl"><Coins className="size-6 text-gold"/>Мой доход</h2>{periodControl}</div>
            <div className="mt-4 grid grid-cols-2 gap-2 sm:gap-3 xl:grid-cols-4">
              {[
                { label: 'Доход по начислениям', value: selected?.income_rub, icon: Coins },
                { label: 'Первая линия', value: selected?.level1.commission_rub, icon: Users },
                { label: 'Вторая линия', value: selected?.level2.commission_rub, icon: Network },
                { label: 'От повторов', value: selected?.repeat_rub, icon: Repeat2 },
              ].map(({label,value,icon: Icon}) => <div key={label} className="min-w-0 rounded-2xl border border-border/70 bg-secondary/40 p-3 sm:p-4"><div className="flex items-center gap-2 text-xs sm:text-sm"><Icon className="size-5 shrink-0 text-gold"/><span>{label}</span></div><p className="mt-3 break-words text-lg font-semibold tabular-nums sm:text-2xl">{money(value)}</p></div>)}
            </div>
            <div className="mt-3 grid grid-cols-2 divide-border/40 rounded-2xl border border-border/60 bg-secondary/25 p-2 sm:grid-cols-5">
              {[
                { label: 'Рефералов всего', n: data ? data.team_counts.level1 + data.team_counts.level2 : undefined, icon: Users },
                { label: '1 линия', n: data?.team_counts.level1, icon: Users },
                { label: '2 линия', n: data?.team_counts.level2, icon: Network },
                { label: 'Покупок', n: selected?.purchase_count, icon: ShoppingCart },
                { label: 'Повторов', n: selected?.repeat_count, icon: Repeat2 },
              ].map(({label,n,icon: Icon}) => <div key={label} className="min-w-0 p-2"><div className="flex items-center gap-1.5 text-xs text-muted-foreground"><Icon className="size-4 shrink-0 text-gold"/>{label}</div><p className="mt-1 text-lg font-semibold tabular-nums">{count(n)}</p></div>)}
            </div>
            <p className="mt-2 text-xs text-muted-foreground">Московское время · покупки с комиссией — по дате начисления, старые покупки без комиссии — по дате счёта; команда — текущая. Неделя: 7 дней, месяц: 30 дней.</p>
          </section>
          <div className="grid min-w-0 gap-3 md:grid-cols-2">{balance}{conditions}</div>
          <section className={panel}><h2 className="flex items-center gap-2 font-semibold"><Link2 className="size-5 text-gold"/>Моя реферальная ссылка</h2><p className="mt-1 text-xs text-muted-foreground">Делитесь ссылкой — новые пользователи закрепляются за вами по правилам программы.</p><div className="mt-4 flex flex-wrap items-center gap-2"><div className="min-w-0 flex-[1_1_16rem] break-all rounded-full border border-border/65 bg-background/50 px-4 py-3 text-sm">{referralLink || 'Ссылка временно недоступна'}</div><Button disabled={!referralLink || stale} onClick={() => void copy()} className="h-11 flex-1 rounded-full bg-gold text-primary-foreground sm:flex-none"><Copy className="mr-2 size-4"/>Скопировать ссылку</Button></div></section>
          <section className={panel}><h2 className="font-serif text-xl">Оборот и вознаграждения</h2>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">{([1,2] as const).map(level => { const line = level === 1 ? selected?.level1 : selected?.level2; return <div key={level} className="rounded-2xl border border-border/60 bg-secondary/25 p-3"><h3 className="font-medium text-gold">{level === 1 ? 'Первая линия' : 'Вторая линия'}</h3><dl className="mt-3 space-y-2 text-sm"><div className="flex justify-between gap-2"><dt>Покупок</dt><dd>{count(line?.payments)}</dd></div><div className="flex justify-between gap-2"><dt>Оборот</dt><dd>{money(line?.turnover_rub)}</dd></div><div className="flex justify-between gap-2"><dt>Вознаграждение</dt><dd className="text-emerald-400">{money(line?.commission_rub)}</dd></div></dl></div> })}</div>
            <div className="mt-3 flex flex-wrap justify-between gap-2 border-t border-border/50 pt-3 text-sm"><span>Общий оборот: <strong>{money(selected?.turnover_rub)}</strong></span><span>Подтверждённый доход с покупок: <strong>{money(selected?.commission_rub)}</strong></span></div>
          </section>
        </>}
        {section === 'rules' && <>{conditions}<section className={panel}><h2 className="font-serif text-xl">Правила программы</h2><div className="mt-3 space-y-3 text-sm leading-6 text-muted-foreground"><p>Первая линия — приглашённые вами пользователи. Вторая — пользователи, приглашённые вашими рефералами.</p><p>Комиссии рассчитываются по подтверждённым покупкам и зафиксированным условиям платежа. Вознаграждения за повторы поступают по журналу начислений.</p><p>Доступный баланс учитывает заявки, ожидающие выплаты. Минимум для заявки: {money(data?.minimum_withdrawal_rub)}. Действующие правила вывода применяются в Telegram.</p><p>Исторические записи и текущие ставки могут различаться. Неполные записи не восстанавливаются по текущим процентам.</p></div></section></>}
        {(section === 'referrals' || section === 'repeats' || section === 'withdrawals') && <>
          {section === 'withdrawals' && balance}
          <section className={panel}>
            <h2 className="font-serif text-xl">{section === 'referrals' ? 'Моя команда' : section === 'repeats' ? 'Начисления за повторы' : 'История выплат'}</h2>
            {section !== 'withdrawals' && <div className="mt-3">{periodControl}</div>}
            {section === 'referrals' && <><div className="mt-3 flex flex-wrap gap-2">{([['team','Рефералы'],['payments','Покупки']] as const).map(([detail,label]) => <button key={detail} className={activeClass(query.detail === detail)} aria-pressed={query.detail === detail} onClick={() => update({ detail })}>{label}</button>)}{([1,2] as const).map(level => <button key={level} className={activeClass(query.level === level)} aria-pressed={query.level === level} onClick={() => update({ level })}>{level} линия</button>)}</div>
            {query.detail === 'team' && <form className="mt-3 flex gap-2" onSubmit={event => {event.preventDefault(); update({search})}}><input aria-label="Поиск реферала" className="min-w-0 flex-1 rounded-xl border border-border bg-background px-3 py-2 text-sm" placeholder="Имя, username или номер" maxLength={80} value={search} onChange={event => setSearch(event.target.value)}/><Button type="submit" variant="outline">Найти</Button></form>}<p className="mt-2 text-xs text-muted-foreground">{query.detail === 'team' ? 'Текущая команда, подтверждённые покупки и сохранённые начисления за всё время.' : 'Подтверждённые покупки за выбранный период, включая старые операции без записи комиссии.'}</p></>}
            {section === 'repeats' && <p className="mt-3 text-sm">Повторов: <strong>{count(selected?.repeat_count)}</strong> · Доход: <strong className="text-gold">{money(selected?.repeat_rub)}</strong></p>}
            {stale ? <p className="py-5 text-sm text-muted-foreground">Ожидаем актуальные записи</p> : <div className="mt-3 divide-y divide-border/55">
              {!data?.entries.length && <p className="py-6 text-sm text-muted-foreground">Нет записей за выбранный период.</p>}
              {data?.entries.map(entry => <div key={entry.id} className="flex flex-wrap items-start justify-between gap-3 py-3 text-sm"><div className="min-w-0 flex-1"><p className="break-words font-medium">{section === 'withdrawals' ? 'Заявка #' + entry.id : entry.name || 'Пользователь'}</p>{entry.username && <p className="break-all text-xs text-muted-foreground">@{entry.username}</p>}<p className="mt-1 text-xs text-muted-foreground">{query.detail === 'team' ? 'Привязка: ' + stamp(entry.joined_at) : stamp(entry.created_at)}</p>{query.detail === 'team' && <p className="text-xs text-muted-foreground">Покупок: {count(entry.payments)}{Boolean(entry.unrecorded_payments) && ` · Без записи комиссии: ${count(entry.unrecorded_payments)}`}</p>}{query.detail === 'payments' && <p className="text-xs text-muted-foreground">{entry.commission_recorded === false ? 'Историческая покупка: комиссия не зафиксирована' : `Ставка: ${entry.percent}%`}</p>}{query.detail === 'payments' && entry.invoice_at && entry.commission_recorded !== false && <p className="text-xs text-muted-foreground">Счёт: {stamp(entry.invoice_at)}</p>}{section === 'withdrawals' && <p className="text-xs text-muted-foreground">{statusLabels[entry.status || ''] || entry.status || 'Неизвестный статус'}</p>}</div><div className="max-w-full text-right tabular-nums"><p>{money(section === 'withdrawals' || section === 'repeats' ? entry.amount_rub : entry.turnover_rub)}</p>{section === 'referrals' && <p className="mt-1 text-xs text-emerald-400">{entry.commission_recorded === false ? 'Нет записи комиссии' : `Начислено: ${money(entry.commission_rub)}`}</p>}</div></div>)}
            </div>}
            <div className="mt-3 flex justify-between gap-2"><Button variant="outline" disabled={stale || !data || data.offset === 0} onClick={() => update({offset: Math.max(0,(data?.offset || 0)-20)})}>Назад</Button><Button variant="outline" disabled={stale || data?.next_offset == null} onClick={() => update({offset:data?.next_offset ?? 0})}>Далее</Button></div>
          </section>
        </>}
      </div>
    </div>
  </section>
}
