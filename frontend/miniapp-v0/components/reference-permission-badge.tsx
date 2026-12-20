import type { FeedItem } from '@/lib/types'

const labels = {
  granted: ['Оригиналы разрешены', 'Автор разрешил использовать оригиналы при повторе'],
  not_granted: ['Нет разрешения', 'Нет разрешения на использование оригиналов в этой цепочке'],
  replaceable: ['Свои референсы', 'Для повтора используйте свои референсы'],
  no_references: ['Без референсов', 'У исходной работы нет референсов'],
  unavailable: ['Статус недоступен', 'Не удалось проверить разрешение на оригиналы'],
} as const

export function ReferencePermissionBadge({ status, compact }: { status?: FeedItem['reference_permission']; compact?: boolean }) {
  if (!status || !labels[status]) return null
  const [short, full] = labels[status]
  return (
    <span className="inline-flex max-w-full rounded-md bg-background/95 px-1.5 py-0.5 text-[10px] font-medium leading-tight text-foreground"
      title={full} aria-label={full}>
      {compact ? short : full}
    </span>
  )
}
