import { useState } from 'react'
import { ZoomIn, Check, LockKeyhole } from 'lucide-react'
import { Dialog, DialogTrigger, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { normalizeMiniAppMediaUrl } from '@/lib/media-url'
import type { TaskDetail, TrendUserField } from '@/lib/types'

export function bindKnownPhotos(
  fields: TrendUserField[], retained: Set<number>,
  hints: TaskDetail['repeat_photo_targets'], eligible: TaskDetail['repeat_image_slot_indices'],
) {
  if (!hints?.length) return fields
  const name = (value: string) => value.trim().toLowerCase()
  const used = new Set(fields.filter(f => f.image_choices?.length).map(f => f.image_slot_index))
  return fields.map(field => {
    if (!field.image_choices?.length || field.image_slot_index != null || !name(field.label)) return field
    const matches = hints.filter(hint => name(hint.label) === name(field.label))
    if (matches.length !== 1) return field
    const index = matches[0].index
    if (!eligible?.includes(index) || used.has(index) || retained.has(index)) return field
    used.add(index)
    return { ...field, image_slot_index: index }
  })
}

export function PhotoTarget({ index, label, url, selected, disabled, choose }: {
  index: number
  label?: string
  url?: string
  selected: boolean
  disabled: boolean
  choose: () => void
}) {
  const [failed, setFailed] = useState('')
  const src = normalizeMiniAppMediaUrl(url)
  const visible = src && failed !== src
  const title = 'Фото ' + (index + 1) + (label ? ' · ' + label : '')
  return <div className="relative min-w-0">
    <button type="button" aria-label={title} aria-pressed={selected} disabled={disabled} onClick={choose}
      className="relative h-full w-full overflow-hidden rounded-xl border-2 border-border bg-secondary/40 p-1 text-xs text-foreground aria-pressed:border-cyan disabled:opacity-50">
      {visible ? <img src={src} alt="" loading="lazy" onError={() => setFailed(src)}
        className="aspect-square w-full rounded-lg object-contain" />
        : <span className="flex aspect-square flex-col items-center justify-center gap-1 text-muted-foreground">
          <LockKeyhole size={16} />{src ? 'Нет превью' : 'Фото скрыто'}
        </span>}
      <span className="block py-1 [overflow-wrap:anywhere]">{title}</span>
      {selected && <Check className="absolute left-1 top-1 rounded-full bg-cyan p-1 text-black" />}
      {disabled && <span className="block pb-1">Занято</span>}
    </button>
    {visible && <Dialog>
      <DialogTrigger asChild>
        <button type="button" aria-label={'Увеличить ' + title} className="absolute right-0 top-0 grid size-10 place-items-center rounded-xl bg-black/65 text-white">
          <ZoomIn size={18} />
        </button>
      </DialogTrigger>
      <DialogContent aria-describedby={undefined} className="max-w-[94vw] sm:max-w-xl">
        <DialogTitle className="break-words pr-6">{title}</DialogTitle>
        <img src={src} alt={title} className="max-h-[70dvh] w-full object-contain" />
      </DialogContent>
    </Dialog>}
  </div>
}
