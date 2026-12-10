'use client'

import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { getStartParamFallback, prepareTelegramPhotoShare } from '@/lib/api'

export function TelegramPhotoShare() {
  const [token, setToken] = useState('')
  const [compatible, setCompatible] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const inFlight = useRef(false)
  useEffect(() => {
    const target = /^sharephoto_([a-f0-9]{32})$/.exec(getStartParamFallback())
    setToken(target?.[1] || '')
    const telegram = window.Telegram?.WebApp
    setCompatible(Boolean(telegram?.shareMessage && telegram.isVersionAtLeast?.('8.0')))
  }, [])
  if (!token) return null

  async function share() {
    const telegram = window.Telegram?.WebApp
    if (!telegram?.shareMessage || !compatible || inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setMessage('')
    const complete = (sent: boolean) => {
      inFlight.current = false
      setBusy(false)
      setMessage(sent ? 'Фото отправлено.' : 'Фото не отправлено. Для новой попытки снова нажмите «Поделиться» под результатом в боте.')
    }
    try {
      const prepared = await prepareTelegramPhotoShare(token)
      telegram.shareMessage(prepared, complete)
    } catch (error) {
      complete(false)
      setMessage(error instanceof Error ? error.message : 'Не удалось подготовить фото для Telegram.')
    }
  }

  return <section aria-label="Поделиться фотографией в Telegram" className="mx-4 mt-4 space-y-3 rounded-2xl border border-gold/25 bg-card p-4">
    <h2 className="font-semibold">Фото с кнопкой «Повторить»</h2>
    <p className="text-sm text-muted-foreground">Выберите чат или канал и подтвердите отправку в Telegram. Оригинальный промпт и референсы в пост не добавляются.</p>
    {compatible
      ? <Button disabled={busy} onClick={() => void share()}>{busy ? 'Подготавливаем фото…' : 'Выбрать чат или канал'}</Button>
      : <p role="status" className="text-sm">Откройте это окно в обновлённом приложении Telegram.</p>}
    {message && <p role="status" className="text-sm">{message}</p>}
  </section>
}
