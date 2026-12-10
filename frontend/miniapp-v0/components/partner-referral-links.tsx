'use client'

import { Copy } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { copyTextToClipboard } from '@/lib/clipboard'
import { telegramBotReferralLink, webReferralFromPlatformLink } from '@/lib/web-public-links'

export function PartnerReferralLinks({ platformLink, botLink, disabled }: {
  platformLink?: string
  botLink?: string
  disabled?: boolean
}) {
  const links = [
    { label: 'Веб-версия', action: 'Скопировать веб-ссылку', url: webReferralFromPlatformLink(platformLink || '') },
    { label: 'Telegram-бот', action: 'Скопировать ссылку бота', url: telegramBotReferralLink(botLink || '') },
  ]
  async function copy(url: string) {
    if (!url || disabled) return
    try {
      await copyTextToClipboard(url)
      toast.success('Ссылка скопирована')
    } catch { toast.error('Не удалось скопировать ссылку') }
  }
  return <div className="mt-4 grid min-w-0 gap-3">
    {links.map(({ label, action, url }) => <div key={label} className="min-w-0 rounded-2xl border border-border/65 bg-background/45 px-3 py-2.5">
      <p className="text-sm font-semibold text-foreground">{label}</p>
      <p className="mt-1 break-all text-xs leading-5 text-muted-foreground">{url || 'Ссылка временно недоступна'}</p>
      <Button type="button" disabled={!url || disabled} onClick={() => void copy(url)}
        className="mt-2 h-10 w-full rounded-xl bg-gold text-primary-foreground hover:bg-gold/90 sm:w-auto">
        <Copy aria-hidden="true" className="mr-2 size-4"/>{action}
      </Button>
    </div>)}
  </div>
}
