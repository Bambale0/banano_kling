'use client'

import { useApp } from '@/lib/app-context'
import { currentAccountPlatform } from '@/lib/account-platform'
import { ASTRO_TAB_ID, isAstroVisible } from '@/lib/astro-access'
import { PARTNER_TAB_ID } from '@/lib/partner-navigation'
import { cn } from '@/lib/utils'
import { ChristmasMedia, ChristmasGarland } from './christmas-theme'
import { LayoutDashboard, Image, Video, Sparkles, Grid3X3, Images, Flame, UserRound, BriefcaseBusiness } from 'lucide-react'

// Same visual navigation for Telegram's common shell and VK's native actor
// transition. The UI component does not imply that a native API is ready.
const tabs = [
  { id: 0, label: 'Студия', icon: LayoutDashboard },
  { id: 5, label: 'Тренды', icon: Flame },
  { id: 1, label: 'Фото', icon: Image },
  { id: 2, label: 'Видео', icon: Video },
  { id: PARTNER_TAB_ID, label: 'Партнёры', icon: BriefcaseBusiness },
  { id: 4, label: 'Лента', icon: Images },
  { id: 6, label: 'Сервисы', icon: Grid3X3 },
  { id: 7, label: 'Профиль', icon: UserRound },
]

interface AppTabBarProps {
  activeTab: number
  onTabChange: (tab: number) => void
  isVk: boolean
  astroVisible?: boolean
  astroPublic?: boolean
}

/** Presentational shared tab bar: a signed VK actor never mounts TG AppProvider. */
export function AppTabBar({ activeTab, onTabChange, isVk, astroVisible = false }: AppTabBarProps) {
  const visibleTabs = isVk
    ? tabs.filter(tab => tab.id !== PARTNER_TAB_ID)
    : astroVisible
      ? tabs.flatMap(tab => tab.id === PARTNER_TAB_ID ? [tab, { id: ASTRO_TAB_ID, label: 'Астро', icon: Sparkles }] : [tab])
      : tabs

  return (
    <nav aria-label="Разделы приложения" className="christmas-nav fixed bottom-0 left-0 right-0 z-50 px-0 sm:px-3 lg:px-4">
      <ChristmasMedia position="bottom" />
      <div className="mx-auto w-full max-w-[900px] relative z-[1]">
        <div className="christmas-frost christmas-nav-panel glass-strong relative isolate border-t border-border/50 safe-bottom sm:rounded-2xl sm:border">
          <ChristmasGarland position="nav" />
          <ChristmasGarland position="nav-bottom" />
          <div className="relative z-[1] flex items-stretch justify-around px-2 py-1 lg:px-3 lg:py-1.5">
            {visibleTabs.map(tab => {
              const isActive = activeTab === tab.id
              const Icon = tab.icon
              return <button
                key={tab.id}
                type="button"
                aria-label={tab.label}
                aria-current={isActive ? 'page' : undefined}
                onClick={() => onTabChange(tab.id)}
                className={cn(
                  'christmas-nav-tab relative flex flex-col items-center justify-center',
                  'min-w-0 flex-1 py-2 px-0.5 rounded-xl lg:py-1.5',
                  'transition-all duration-300 ease-out',
                  'focus:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                  isActive ? 'text-gold' : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {isActive && <span className="absolute inset-x-2 top-0 h-0.5 rounded-full bg-gold" style={{
                  animation: 'fadeSlideIn 0.3s ease-out',
                }} />}
                <span className={cn(
                  'transition-transform duration-300',
                  isActive ? 'scale-110' : 'scale-100',
                )}>
                  <Icon className="w-5 h-5" strokeWidth={isActive ? 2.5 : 2} />
                </span>
                <span className={cn(
                  'max-w-full truncate text-[9px] mt-1 font-medium',
                  'transition-all duration-300',
                  isActive ? 'opacity-100' : 'opacity-70',
                )}>
                  {tab.label}
                </span>
                {isActive && <span className="absolute inset-0 rounded-xl bg-gold/5 pointer-events-none" />}
              </button>
            })}
          </div>
        </div>
      </div>
      <style jsx>{`
        @keyframes fadeSlideIn {
          from { opacity: 0; transform: scaleX(0); }
          to { opacity: 1; transform: scaleX(1); }
        }
      `}</style>
    </nav>
  )
}

export function TabNav() {
  const { activeTab, setActiveTab, state } = useApp()
  return <AppTabBar
    activeTab={activeTab}
    onTabChange={setActiveTab}
    isVk={currentAccountPlatform() === 'vk'}
    astroVisible={isAstroVisible(state)}
    astroPublic={state.user.astroFactsEnabled === true}
  />
}
