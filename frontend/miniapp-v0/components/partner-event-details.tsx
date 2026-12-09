import type { PartnerDashboard, PartnerDetail } from '@/lib/api'

type Entry = PartnerDashboard['entries'][number]

const noData = 'нет данных'
const moscowDate = new Intl.DateTimeFormat('ru-RU', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/Moscow',
})
const credits = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3 })
const repeatSources = new Map([['feed', 'Публикация из ленты'], ['prompt', 'Опубликованный промпт']])
const payoutStatuses = new Map([
  ['requested', 'На рассмотрении'], ['completed', 'Отмечено выплаченным'],
  ['approved', 'Одобрено'], ['cancelled', 'Отменено'],
])

function DateValue({ value }: { value?: string | null }) {
  const date = value ? new Date(value) : null
  return date && Number.isFinite(date.getTime())
    ? <time dateTime={date.toISOString()}>{moscowDate.format(date)} МСК</time>
    : noData
}

export function PartnerEventDetails({ detail, entry }: { detail: PartnerDetail; entry: Entry }) {
  return <div className="mt-1 space-y-0.5 break-words text-xs text-muted-foreground">
    {detail === 'team' && <p>Привязка: <DateValue value={entry.joined_at}/></p>}
    {detail === 'payments' && <>
      <p>Покупка подтверждена</p>
      <p>Счёт выставлен: <DateValue value={entry.invoice_at ?? (entry.commission_recorded === false ? entry.created_at : null)}/></p>
      {entry.commission_recorded === true && <p>Дата начисления комиссии: <DateValue value={entry.created_at}/></p>}
    </>}
    {detail === 'repeats' && <>
      <p>Дата начисления за повтор: <DateValue value={entry.created_at}/></p>
      <p>Источник повтора: {repeatSources.get(entry.source_type ?? '') ?? noData}</p>
      <p>Расход за повтор: {typeof entry.credits_spent === 'number' && Number.isFinite(entry.credits_spent) ? `${credits.format(entry.credits_spent)} 🍌` : noData}</p>
    </>}
    {detail === 'withdrawals' && <>
      <p>Статус: {payoutStatuses.get(entry.status ?? '') ?? noData}</p>
      <p>Дата заявки: <DateValue value={entry.created_at}/></p>
      {entry.updated_at && entry.updated_at !== entry.created_at && <p>Обновление записи: <DateValue value={entry.updated_at}/></p>}
      {entry.status === 'completed' && <p>Фактическая дата выплаты: {noData}</p>}
    </>}
  </div>
}
