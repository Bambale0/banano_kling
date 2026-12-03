'use client'

import { useApp } from '@/lib/app-context'
import { Banana, RefreshCw, Wifi } from 'lucide-react'
import { BRAND_NAME } from '@/lib/brand'
import { cn } from '@/lib/utils'
import { ChristmasMedia, ChristmasGarland, ChristmasBow, ChristmasHat } from './christmas-theme'
import { isTelegramPaymentSurface } from '@/lib/web-payments'

export function HeroHeader() {
  const { state, refreshTasks, openBalance } = useApp()
  const { user, mode, lastSync, isLoading } = state

  const formatTime = (date: Date | null) => {
    if (!date) return '—'
    return date.toLocaleTimeString('ru-RU', {
      hour: '2-digit',
      minute: '2-digit',
    })
  }

  return (
    <header className="sticky miniapp-sticky-header z-40 bg-background px-3 pb-2 pt-3 sm:px-4 lg:px-6">
      <ChristmasMedia position="top" />
      <div className="relative z-[1] mx-auto w-full max-w-[1180px]">
        <div className="christmas-frost christmas-header-panel relative flex items-center justify-between gap-3 rounded-2xl border border-border/50 bg-card/55 px-3 py-2.5 shadow-lg shadow-background/30">
          <ChristmasGarland position="header" />
          <ChristmasBow className="christmas-header-bow" />
          <div className="christmas-brand relative min-w-0">
            <ChristmasHat />
            <div className="truncate text-xs font-black tracking-[0.16em] text-gold">
              {BRAND_NAME}
            </div>
            <div className="mt-0.5 inline-flex items-center gap-1.5 text-[10px] font-semibold text-success">
              <Wifi className="h-3 w-3" />
              <span>{mode === 'live' ? 'Онлайн' : 'Telegram'}</span>
              <span className="h-1.5 w-1.5 rounded-full bg-success" />
            </div>
          </div>

          <div className="flex items-center gap-2">
            {isTelegramPaymentSurface() ? (
              <button aria-label="Оплатить Stars" onClick={() => openBalance({ nativeStars: true })}
                className="christmas-control relative rounded-full border border-gold/25 px-2 py-1.5 text-xs text-gold">⭐ Stars</button>
            ) : null}
            <button
              onClick={refreshTasks}
              disabled={isLoading}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1.5 text-xs text-muted-foreground',
                'transition-colors hover:bg-secondary/70 hover:text-foreground',
                'disabled:opacity-50'
              )}
            >
              <RefreshCw className={cn('h-3.5 w-3.5', isLoading && 'animate-spin')} />
              <span>{formatTime(lastSync)}</span>
            </button>

            <button
              onClick={() => openBalance()}
              className="christmas-control relative inline-flex items-center gap-2 rounded-full border border-gold/25 bg-gold/10 px-3 py-1.5 transition-colors hover:bg-gold/15"
            >
              <Banana className="h-4 w-4 text-gold" />
              <span className="text-sm font-bold text-gold">{user.credits}</span>
            </button>
          </div>
        </div>
      </div>
    </header>
  )
}
