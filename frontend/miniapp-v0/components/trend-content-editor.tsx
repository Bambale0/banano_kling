'use client'

import { useEffect, useState } from 'react'
import { trendContent, type TrendContent } from '@/lib/trend-admin-api'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'

export function TrendContentEditor({ trendId, disabled, onSaved }: {
  trendId: number
  disabled: boolean
  onSaved: (title: string) => Promise<void>
}) {
  const [original, setOriginal] = useState<TrendContent | null>(null)
  const [title, setTitle] = useState('')
  const [prompt, setPrompt] = useState('')
  const [model, setModel] = useState('')
  const [captions, setCaptions] = useState<Record<string, string>>({})
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    let cancelled = false
    setOriginal(null)
    setError('')
    setSaved(false)
    trendContent(trendId).then((content) => {
      if (cancelled) return
      setOriginal(content)
      setTitle(content.title)
      setPrompt(content.prompt_text)
      setModel(content.model || '')
      setCaptions(Object.fromEntries((content.photo_slots || []).map(slot => [slot.key, slot.label])))
    }).catch((reason) => {
      if (!cancelled) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить промпт')
    })
    return () => { cancelled = true }
  }, [trendId])

  const save = async () => {
    if (!original || saving || disabled) return
    setSaving(true)
    setSaved(false)
    setError('')
    try {
      const updated = await trendContent(trendId, {
        title, revision: original.revision,
        ...(model !== (original.model || '') ? { model } : {}),
        ...(original.prompt_editable ? { prompt_text: prompt } : {}),
        ...(original.photo_slots?.length ? { photo_slot_labels: Object.fromEntries(original.photo_slots.flatMap(slot => captions[slot.key] !== slot.label ? [[slot.key, captions[slot.key] || '']] : [])) } : {}),
      })
      setOriginal(updated)
      setTitle(updated.title)
      setPrompt(updated.prompt_text)
      setModel(updated.model || '')
      setCaptions(Object.fromEntries((updated.photo_slots || []).map(slot => [slot.key, slot.label])))
      await onSaved(updated.title)
      setSaved(true)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Не удалось сохранить тренд')
    } finally {
      setSaving(false)
    }
  }

  return <div className="space-y-3">
    {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
    {!original && !error ? <p role="status">Загружаю название и промпт…</p> : null}
    {original ? <>
      <label className="block text-sm">Название тренда
        <input aria-label="Название тренда" maxLength={80} value={title} disabled={saving}
          onChange={(event) => { setTitle(event.target.value); setSaved(false) }}
          className="mt-1 w-full rounded-lg border border-border bg-background p-2" />
      </label>
      {original.model ? <label className="block space-y-1 text-sm">Модель тренда
        <select aria-label="Модель тренда" value={model} disabled={disabled || saving || !original.model_options?.length}
          onChange={event => { setModel(event.target.value); setSaved(false) }}
          className="w-full rounded-lg border border-border bg-background p-2">
          <option value={original.model}>{original.model_label || original.model}</option>
          {original.model_options?.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
        </select>
        {!original.model_options?.length ? <span className="block text-xs text-muted-foreground">Нет других моделей, совместимых с этим рецептом.</span> : null}
        {model !== original.model ? <span className="block text-xs text-muted-foreground">
          <span className="block">{original.model_options?.find(option => option.id === model)?.summary}</span>
          Новая модель и указанные настройки будут применены к следующим повторам. Цена будет рассчитана заново.
        </span> : null}
      </label> : null}
      {original.prompt_editable ? <label className="block text-sm">Промпт тренда — виден только администраторам
        <Textarea aria-label="Промпт тренда" value={prompt} disabled={saving} rows={8} maxLength={original.prompt_max_length ?? 30000}
          onChange={(event) => { setPrompt(event.target.value); setSaved(false) }} />
      </label> : <p className="text-xs text-muted-foreground">Для этого тренда промпт редактируется в исходном рецепте.</p>}
      {original.photo_slots?.length ? <section className="space-y-2" aria-label="Подписи фото">
        <p className="text-sm font-semibold">Подписи заменяемых фото</p>
        <p className="text-xs text-muted-foreground">При повторе пользователь увидит эти названия вместо номеров фото.</p>
        {original.photo_slots.map(slot => <label key={slot.key} className="block space-y-1 text-sm">{slot.placeholder}
          <input aria-label={`Подпись фото: ${slot.placeholder}`} className="w-full rounded-lg border border-border bg-background p-2" maxLength={80}
            placeholder={slot.placeholder} value={captions[slot.key] || ''} disabled={saving}
            onChange={event => { setCaptions(old => ({ ...old, [slot.key]: event.target.value })); setSaved(false) }} />
        </label>)}
      </section> : null}
      <p className="text-xs text-muted-foreground">Изменения применяются к новым повторам. Сохраните ссылки на референсы и переменные шаблона.</p>
      <Button type="button" disabled={disabled || saving || !title.trim() || (original.prompt_editable && !prompt.trim())}
        onClick={() => void save()}>{saving ? 'Сохраняю…' : original.photo_slots?.length || model !== (original.model || '') ? 'Сохранить изменения' : original.prompt_editable ? 'Сохранить название и промпт' : 'Сохранить название'}</Button>
      {saved ? <p role="status" className="text-sm">Изменения сохранены</p> : null}
    </> : null}
  </div>
}
