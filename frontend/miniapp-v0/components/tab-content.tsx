'use client'

import dynamic from 'next/dynamic'
import { useEffect, type ComponentType } from 'react'
import { useApp } from '@/lib/app-context'
import { currentAccountPlatform } from '@/lib/account-platform'
import { ASTRO_TAB_ID, effectiveTabId } from '@/lib/astro-access'
import { PARTNER_TAB_ID } from '@/lib/partner-navigation'
import { AnimatePresence, motion } from 'framer-motion'
import { StudioTab } from './tabs/studio-tab'

function TabLoading() {
  return (
    <div className="space-y-3 px-3 py-4 sm:px-4" role="status" aria-label="Загрузка раздела">
      <div className="h-7 w-36 animate-pulse rounded-lg bg-secondary/70" />
      <div className="grid grid-cols-2 gap-3">
        <div className="h-36 animate-pulse rounded-2xl bg-secondary/50" />
        <div className="h-36 animate-pulse rounded-2xl bg-secondary/50" />
      </div>
    </div>
  )
}

const dynamicTab = (loader: () => Promise<{ default: ComponentType }>) =>
  dynamic(loader, { loading: TabLoading })

const PhotoTab = dynamicTab(() => import('./tabs/photo-tab').then((module) => ({ default: module.PhotoTab })))
const VideoTab = dynamicTab(() => import('./tabs/video-tab').then((module) => ({ default: module.VideoTab })))
const MotionTab = dynamicTab(() => import('./tabs/motion-tab').then((module) => ({ default: module.MotionTab })))
const FeedTab = dynamicTab(() => import('./tabs/feed-tab').then((module) => ({ default: module.FeedTab })))
const TrendsTab = dynamicTab(() => import('./tabs/trends-tab').then((module) => ({ default: module.TrendsTab })))
const ServicesTab = dynamicTab(() => import('./tabs/services-tab').then((module) => ({ default: module.ServicesTab })))
const ProfileTab = dynamicTab(() => import('./tabs/profile-tab').then((module) => ({ default: module.ProfileTab })))
const PartnerTab = dynamicTab(() => import('./tabs/partner-tab').then((module) => ({ default: module.PartnerTab })))
const AstroTab = dynamic(() => import('./tabs/astro-tab').then((module) => module.AstroTab), { loading: TabLoading })

function AstroTabContent() {
  const { state } = useApp()
  return <AstroTab pricesAllowed={state.mode === 'live' && (state.user.isAdmin === true || state.user.astroFactsEnabled === true)} reportsAllowed={state.mode === 'live' && state.user.isAdmin === true} />
}

const tabComponents = [StudioTab, PhotoTab, VideoTab, MotionTab, FeedTab, TrendsTab, ServicesTab, ProfileTab, AstroTabContent]

export function TabContent() {
  const { activeTab, setActiveTab, state } = useApp()
  const isVk = currentAccountPlatform() === 'vk'
  const guardedTab = effectiveTabId(activeTab, state)
  // VK remains independent of Telegram-only Motion and Astro.
  const effectiveTab = isVk && guardedTab === 3 ? 2 : isVk && guardedTab === ASTRO_TAB_ID ? 0 : guardedTab
  const ActiveComponent = effectiveTab === PARTNER_TAB_ID && !isVk ? PartnerTab : tabComponents[effectiveTab] || StudioTab

  useEffect(() => {
    if (isVk && activeTab === 3) setActiveTab(2)
    if (isVk && (activeTab === ASTRO_TAB_ID || activeTab === PARTNER_TAB_ID)) setActiveTab(0)
  }, [isVk, activeTab, setActiveTab])

  useEffect(() => {
    const prefetchTimer = window.setTimeout(() => {
      void import('./tabs/feed-tab')
    }, 800)
    return () => window.clearTimeout(prefetchTimer)
  }, [])

  return (
    <div className="relative">
      <AnimatePresence mode="wait">
        <motion.div
          key={effectiveTab}
          initial={false}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ 
            duration: 0.25, 
            ease: [0.25, 0.46, 0.45, 0.94] 
          }}
        >
          <ActiveComponent />
        </motion.div>
      </AnimatePresence>
    </div>
  )
}
