'use client'

import { useApp } from '@/lib/app-context'

export function PartnerRateSupport() {
  const { state } = useApp()
  // Match the existing NEUROMIX Support panel's server-configured Telegram contact.
  const contact = (state?.user?.supportContact || '').trim()
  const url = /^@[A-Za-z0-9_]{5,32}$/.test(contact) ? `https://t.me/${contact.slice(1)}` : ''
  return <p className="mt-3 break-words text-xs leading-relaxed text-muted-foreground">
    Хотите увеличить процент? Напишите в {url ? <a
      href={url}
      rel="noopener noreferrer"
      target="_blank"
      className="font-medium text-gold underline underline-offset-2 focus-visible:outline focus-visible:outline-gold"
      onClick={event => {
        const telegram = window.Telegram?.WebApp
        if (typeof telegram?.openTelegramLink === 'function') {
          event.preventDefault()
          telegram.openTelegramLink(url)
        }
      }}
    >поддержку</a> : 'поддержку'}. Каждую заявку рассматриваем индивидуально.
  </p>
}
