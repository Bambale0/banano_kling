'use client'

import { useState } from 'react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Button } from '@/components/ui/button'
import { PartnerEventDetails } from '@/components/partner-event-details'
import { executeMiniAppAction, type PartnerDashboard, type PartnerDetail, type PartnerPeriod, type PartnerQuery } from '@/lib/api'
import { toast } from 'sonner'

const periods: { key: PartnerPeriod; label: string }[] = [
  { key: 'today', label: 'Сегодня' }, { key: 'week', label: '7 дней' },
  { key: 'month', label: '30 дней' }, { key: 'all', label: 'Всё время' },
]
export const initialPartnerQuery: PartnerQuery = {
  dashboard: true, detail: 'team', level: 1, offset: 0, search: '', period: 'all',
}
const money = (value: number | null | undefined) => typeof value === 'number'
  ? new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB', maximumFractionDigits: 2 }).format(value)
  : '—'

export function PartnerDashboardView({ data, query, onQuery, loading }: {
  data: PartnerDashboard; query: PartnerQuery; onQuery: (query: PartnerQuery) => void; loading: boolean
}) {
  const [chartDays, setChartDays] = useState<7 | 30>(7)
  const [search, setSearch] = useState(query.search)
  const [sending, setSending] = useState(false)
  const selected = data.periods[query.period]
  const entriesReady = !loading && data.detail === query.detail
  const incompleteHistory = !data.ledger_totals_match || data.history_coverage?.status === 'incomplete'
  const update = (patch: Partial<PartnerQuery>) => onQuery({ ...query, offset: 0, ...patch })
  const card = 'rounded-2xl border border-border/60 bg-secondary/20 p-4'
  const tab = (active: boolean) => 'min-h-10 rounded-xl px-3 py-2 text-sm transition-colors ' +
    (active ? 'bg-gold/15 text-gold ring-1 ring-gold/30' : 'bg-secondary/30 text-muted-foreground hover:text-foreground')
  async function payout() {
    setSending(true)
    try {
      await executeMiniAppAction('show_partner')
      toast.success('Меню вывода отправлено в Telegram')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Откройте партнёрское меню в Telegram')
    } finally { setSending(false) }
  }
  return <section className="space-y-5" aria-label="Статистика партнёра">
    <div className="grid gap-3 lg:grid-cols-[1.25fr_1fr]">
      <div className="rounded-3xl border border-gold/35 bg-gradient-to-br from-gold/15 via-background to-emerald-500/10 p-5">
        <p className="text-sm text-muted-foreground">Доступно к выводу</p>
        <p className="mt-2 break-words font-serif text-3xl tabular-nums text-gold sm:text-4xl">{money(data.available_rub)}</p>
        <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
          <div><dt className="text-muted-foreground">В обработке</dt><dd className="tabular-nums">{money(data.pending_rub)}</dd></div>
          <div><dt className="text-muted-foreground">Уже выплачено</dt><dd className="tabular-nums">{money(data.withdrawn_rub)}</dd></div>
        </dl>
        <Button className="mt-4 w-full bg-gold text-primary-foreground hover:bg-gold/90" onClick={() => void payout()} disabled={sending || loading || data.available_rub < data.minimum_withdrawal_rub}>Оформить вывод в Telegram</Button>
        <p className="mt-2 text-xs text-muted-foreground">Минимум для заявки: {money(data.minimum_withdrawal_rub)}. Вывод проходит по действующим правилам.</p>
      </div>
      <div className={card}>
        <h3 className="font-serif text-xl">Твоя команда</h3>
        <div className="mt-4 grid grid-cols-2 gap-2">
          {([1, 2] as const).map(level => <button key={level} aria-pressed={query.detail === 'team' && query.level === level} className={tab(query.detail === 'team' && query.level === level)} onClick={() => update({ detail: 'team', level })} disabled={loading}>
            <span className="block text-xs">{level === 1 ? 'Первая линия' : 'Вторая линия'}</span>
            <span className="mt-1 block font-serif text-2xl tabular-nums">{level === 1 ? data.team_counts.level1 : data.team_counts.level2}</span>
          </button>)}
        </div>
        <div className="mt-4 flex justify-between text-sm"><span className="text-muted-foreground">Всего участников</span><strong>{data.team_counts.level1 + data.team_counts.level2}</strong></div>
      </div>
    </div>
    {incompleteHistory && <div role="status" className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-foreground">
      <p>Исторические счётчики не совпадают с журналом или обнаружены покупки без записи начисления. Оборот включает подтверждённые покупки, доход — только сохранённые начисления. Накопленный оборот аккаунта: {money(data.account_turnover_rub)}. Доступный баланс берётся из финансового счёта, а не пересчитывается.</p>
      {!!data.history_coverage?.unmatched_direct_payments && <p className="mt-2 text-xs">Покупок без подтверждённой записи первой линии: {data.history_coverage.unmatched_direct_payments}. Сумма покупок: {money(data.history_coverage.unmatched_direct_turnover_rub)}. Это не сумма задолженности или невыплаченных комиссий.</p>}
    </div>}
    <div className={card}>
      <div className="flex flex-wrap items-baseline justify-between gap-2"><h3 className="font-serif text-xl">Твой заработок</h3><span className="text-xs text-muted-foreground">Московское время · {incompleteHistory ? "неполная история" : "по журналу"}</span></div>
      <div className="mt-3 grid grid-cols-2 gap-2 lg:grid-cols-4">
        {periods.map(({ key, label }) => <button key={key} aria-pressed={query.period === key} className={tab(query.period === key) + ' text-left'} onClick={() => update({ period: key })} disabled={loading}>
          <span className="block text-xs">{label}</span>
          <strong className="mt-2 block break-words text-lg tabular-nums text-foreground">{money(data.periods[key].income_rub)}</strong>
          {incompleteHistory && key === 'all' && <span className="mt-1 block text-[11px] text-muted-foreground">По журналу, не полный итог</span>}
        </button>)}
      </div>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-sm font-medium">Динамика начислений</h4>
        <div className="flex gap-1">{([7, 30] as const).map(days => <button key={days} aria-pressed={chartDays === days} className={tab(chartDays === days)} onClick={() => setChartDays(days)}>{days} дней</button>)}</div>
      </div>
      <div className="mt-3 h-44 min-w-0" role="img" aria-label="График начислений за выбранный период">
        <ResponsiveContainer width="100%" height="100%"><AreaChart data={data.chart.slice(-chartDays)} margin={{ left: 0, right: 8, top: 8, bottom: 0 }}>
          <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false}/>
          <XAxis dataKey="day" tickFormatter={day => String(day).slice(5).split('-').reverse().join('.')} tick={{ fontSize: 10 }} minTickGap={20}/>
          <YAxis width={48} tick={{ fontSize: 10 }}/>
          <Tooltip formatter={value => money(typeof value === 'number' ? value : undefined)} contentStyle={{ background: 'var(--background)', border: '1px solid var(--border)', borderRadius: 12 }}/>
          <Area type="monotone" dataKey="level1_rub" name="Первая линия" stackId="income" stroke="#34d399" fill="#34d399" fillOpacity={0.18} isAnimationActive={false}/>
          <Area type="monotone" dataKey="level2_rub" name="Вторая линия" stackId="income" stroke="#c9a35c" fill="#c9a35c" fillOpacity={0.18} isAnimationActive={false}/>
          <Area type="monotone" dataKey="repeat_rub" name="Повторы" stackId="income" stroke="#a78bfa" fill="#a78bfa" fillOpacity={0.12} isAnimationActive={false}/>
        </AreaChart></ResponsiveContainer>
      </div>
    </div>
    <div className="grid gap-3 md:grid-cols-2">
      {([1, 2] as const).map(level => {
        const line = level === 1 ? selected.level1 : selected.level2
        return <div key={level} className={card}>
          <h3 className="font-serif text-lg">{level === 1 ? 'Первая линия' : 'Вторая линия'} · {periods.find(p => p.key === query.period)?.label}</h3>
          <dl className="mt-3 space-y-3 text-sm">
            <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Покупок</dt><dd>{line.payments}</dd></div>
            <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Оборот</dt><dd className="tabular-nums">{money(line.turnover_rub)}</dd></div>
            <div className="flex justify-between gap-2 border-t border-border/50 pt-3"><dt>Твоё вознаграждение</dt><dd className="font-semibold tabular-nums text-emerald-400">{money(line.commission_rub)}</dd></div>
          </dl>
        </div>
      })}
    </div>
    <div className={card}>
      <dl className="space-y-2 text-sm">
        <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Оборот обеих линий</dt><dd>{money(selected.turnover_rub)}</dd></div>
        <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Доход с обеих линий</dt><dd>{money(selected.commission_rub)}</dd></div>
        <div className="flex justify-between gap-2"><dt className="text-muted-foreground">Доход за повторы</dt><dd>{money(selected.repeat_rub)}</dd></div>
      </dl>
    </div>
    <div className={card}>
      <h3 className="font-serif text-xl">Детализация</h3>
      <div className="mt-3 flex flex-wrap gap-2" aria-label="Разделы статистики">
        {([['team', 'Рефералы'], ['payments', 'Покупки'], ['repeats', 'Повторы'], ['withdrawals', 'Выплаты']] as [PartnerDetail, string][]).map(([detail, label]) => <button key={detail} aria-pressed={query.detail === detail} className={tab(query.detail === detail)} onClick={() => update({ detail })} disabled={loading}>{label}</button>)}
      </div>
      {(query.detail === 'team' || query.detail === 'payments') && <div className="mt-3 flex gap-2">
        {([1, 2] as const).map(level => <button key={level} aria-pressed={query.level === level} className={tab(query.level === level)} onClick={() => update({ level })} disabled={loading}>{level} линия</button>)}
      </div>}
      {query.detail === 'team' && <form className="mt-3 flex gap-2" onSubmit={event => { event.preventDefault(); update({ search }) }}>
        <input aria-label="Поиск реферала" className="min-w-0 flex-1 rounded-xl border border-border bg-background px-3 py-2 text-sm" value={search} maxLength={80} onChange={event => setSearch(event.target.value)} placeholder="Имя, username или номер"/>
        <Button type="submit" variant="outline" disabled={loading}>Найти</Button>
      </form>}
      <p className="mt-3 text-xs text-muted-foreground">{query.detail === 'team' ? 'Текущая команда; подтверждённые покупки и сохранённые начисления за всё время.' : query.detail === 'payments' ? 'Подтверждённые покупки за выбранный период. При наличии записи берём дату начисления комиссии, иначе дату счёта.' : query.detail === 'repeats' ? 'Начисления за повторы за выбранный период: ваш доход в рублях, расход за повтор в 🍌.' : 'История заявок на вывод без банковских реквизитов.'}</p>
      <div className="mt-3 divide-y divide-border/60" aria-busy={loading}>
        {!entriesReady && <p role="status" className="py-4 text-sm text-muted-foreground">Загружаем записи…</p>}
        {entriesReady && data.entries.length === 0 && <p className="py-4 text-sm text-muted-foreground">Нет записей</p>}
        {entriesReady && data.entries.map(entry => <div key={entry.id} className="flex flex-wrap items-start justify-between gap-3 py-3 text-sm">
          <div className="min-w-0 flex-1">
            <p className="break-words font-medium">{query.detail === 'withdrawals' ? 'Заявка #' + entry.id : query.detail === 'repeats' ? 'Начисление за повтор' : entry.name || 'Пользователь'}</p>
            <PartnerEventDetails detail={query.detail} entry={entry} />
            {query.detail === 'team' && <p className="mt-1 break-all text-xs text-muted-foreground">{entry.username ? '@' + entry.username + ' · ' : ''}#{entry.id} · Покупок: {entry.payments}{Boolean(entry.unrecorded_payments) && ` · Без записи комиссии: ${entry.unrecorded_payments}`}</p>}
            {query.detail === 'payments' && <p className="mt-1 text-xs text-muted-foreground">{entry.commission_recorded === false ? 'Историческая покупка: комиссия не зафиксирована' : `Ставка при начислении: ${entry.percent ?? 'нет данных'}${entry.percent == null ? '' : '%'}`}</p>}
          </div>
          <div className="max-w-full text-right tabular-nums">
            {query.detail === 'repeats' && <p className="text-xs text-muted-foreground">Начислено вам</p>}
            {query.detail === 'payments' && <p className="text-xs text-muted-foreground">Сумма покупки</p>}
            <p>{money(query.detail === 'withdrawals' || query.detail === 'repeats' ? entry.amount_rub : entry.turnover_rub)}</p>
            {(query.detail === 'team' || query.detail === 'payments') && <p className="mt-1 text-xs text-emerald-400">{entry.commission_recorded === false ? 'Нет записи комиссии' : `Начислено: ${money(entry.commission_rub)}`}</p>}
          </div>
        </div>)}
      </div>
      <div className="mt-2 flex justify-between gap-2">
        <Button variant="outline" disabled={loading || data.offset === 0} onClick={() => onQuery({ ...query, offset: Math.max(0, data.offset - 20) })}>Назад</Button>
        <Button variant="outline" disabled={loading || data.next_offset === null} onClick={() => onQuery({ ...query, offset: data.next_offset ?? 0 })}>Далее</Button>
      </div>
    </div>
  </section>
}
