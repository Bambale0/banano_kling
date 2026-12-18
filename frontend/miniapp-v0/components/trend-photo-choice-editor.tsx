'use client'

import { useRef, type Dispatch, type SetStateAction } from 'react'
import type { TrendUserField } from '@/lib/types'
import { RepeatImageOptionsEditor } from '@/components/repeat-image-options-editor'

export function trendPhotoChoicesValid(fields: TrendUserField[], slots: number[]) {
  return fields.every(field => field.label.trim() && field.image_choices?.length &&
    field.image_choices.every(option => option.label.trim()) &&
    slots.includes(field.image_slot_index ?? -1) &&
    fields.filter(other => other.image_slot_index === field.image_slot_index).length === 1)
}

export function TrendPhotoChoiceEditor({ slots, fields, onChange, onBusyChange, disabled, modelLabel, slotLabelOffset = 0, privatePreview = false, keyPrefix, maxFields = 6 }: {
  slots: number[]
  fields: TrendUserField[]
  onChange: Dispatch<SetStateAction<TrendUserField[]>>
  onBusyChange: (key: string, busy: boolean) => void
  disabled: boolean
  modelLabel: string
  slotLabelOffset?: number
  privatePreview?: boolean
  keyPrefix: string
  maxFields?: number
}) {
  const nextId = useRef(0)
  const update = (key: string, patch: Partial<TrendUserField>) =>
    onChange(current => current.map(field => field.key === key ? { ...field, ...patch } : field))
  return <section aria-label={`Варианты фото ${modelLabel}`} className="space-y-3 rounded-xl border border-border p-3">
    <h3 className="text-sm font-medium">Варианты фото при повторе</h3>
    <p className="text-xs text-muted-foreground">Отметьте фото одежды или предмета как заменяемое. Добавьте изображения на выбор. Пользователь сможет выбрать вариант или загрузить своё фото.</p>
    {fields.map(field => <fieldset disabled={disabled} key={field.key} className="space-y-2 rounded-lg border border-border p-2">
      <label className="block text-xs">Название параметра
        <input value={field.label} maxLength={48} onChange={event => update(field.key, { label: event.target.value })} className="mt-1 w-full rounded border border-border bg-background px-2 py-1" />
      </label>
      <label className="block text-xs">Какое фото заменить?
        <select value={field.image_slot_index ?? ''} onChange={event => update(field.key, { image_slot_index: event.target.value ? Number(event.target.value) : undefined })} className="mt-1 w-full rounded border border-border bg-background px-2 py-1">
          <option value="">Выберите фото</option>
          {slots.map(index => <option key={index} value={index} disabled={fields.some(other => other.key !== field.key && other.image_slot_index === index)}>Фото {index + slotLabelOffset}</option>)}
        </select>
      </label>
      <RepeatImageOptionsEditor field={field} privatePreview={privatePreview} onChange={patch => update(field.key, patch)} onBusyChange={busy => onBusyChange(field.key, busy)} />
      <button type="button" className="text-xs text-destructive" onClick={() => {
        onBusyChange(field.key, false)
        onChange(current => current.filter(other => other.key !== field.key))
      }}>Удалить параметр</button>
    </fieldset>)}
    <button type="button" className="rounded border border-border px-3 py-2 text-xs" disabled={disabled || fields.length >= maxFields || !slots.some(index => !fields.some(field => field.image_slot_index === index))}
      onClick={() => {
        const index = slots.find(value => !fields.some(field => field.image_slot_index === value))
        if (index !== undefined) {
          let key: string
          do { key = keyPrefix + (++nextId.current) } while (fields.some(field => field.key === key))
          onChange(current => current.length >= maxFields || current.some(field => field.image_slot_index === index) ? current : [...current, { key, label: current.length ? 'Предмет ' + (current.length + 1) : 'Одежда', type: 'text', image_slot_index: index, required: true, allow_custom_image: true, ...(privatePreview ? { max_length: 80 } : {}) }])
        }
      }}>Добавить параметр</button>
  </section>
}
