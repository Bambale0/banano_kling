import type { FeedItem } from '@/lib/types'

const labels = {
  granted: ['Оригиналы в повторе', 'В повторе используются оригиналы, выбранные для исходной публикации.'],
  not_granted: ['Статус неизвестен', 'Обновите публикацию, чтобы увидеть актуальный статус референсов.'],
  replaceable: ['Нужны свои референсы', 'Для повтора загрузите свои файлы вместо оригиналов.'],
  no_references: ['Промпт без референсов', 'У исходного промпта нет референсов. Если повтор доступен, загружать файлы не нужно.'],
  unavailable: ['Статус неизвестен', 'Не удалось проверить статус референсов.'],
} as const

export function ReferencePermissionBadge({ status, compact }: { status?: FeedItem['reference_permission']; compact?: boolean }) {
  if (!status || !labels[status]) return null
  const [short, full] = labels[status]
  return (
    <span className="inline-flex max-w-full rounded-md bg-background/95 px-1.5 py-0.5 text-[10px] font-medium leading-tight text-foreground"
      aria-label={full}>
      {compact ? short : full}
    </span>
  )
}
