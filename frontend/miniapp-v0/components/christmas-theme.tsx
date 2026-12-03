'use client'

import {
  createContext, useContext, useState, useSyncExternalStore,
  type CSSProperties, type ReactNode,
} from 'react'

type NetworkInfo = EventTarget & { saveData?: boolean; effectiveType?: string }
type DeviceInfo = Navigator & { connection?: NetworkInfo; deviceMemory?: number }

const noMotion = () => false
const noSubscription = () => () => {}
const REDUCED_MOTION = '(prefers-reduced-motion: reduce)'

function motionAllowed(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  const device = navigator as DeviceInfo
  return document.visibilityState !== 'hidden'
    && !window.matchMedia(REDUCED_MOTION).matches
    && !device.connection?.saveData
    && !['slow-2g', '2g'].includes(device.connection?.effectiveType || '')
    && !(typeof device.deviceMemory === 'number' && device.deviceMemory <= 2)
}

function subscribeMotion(notify: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return noSubscription()
  const preference = window.matchMedia(REDUCED_MOTION)
  const connection = (navigator as DeviceInfo).connection
  if (preference.addEventListener) preference.addEventListener('change', notify)
  else preference.addListener(notify)
  document.addEventListener('visibilitychange', notify)
  connection?.addEventListener?.('change', notify)
  return () => {
    if (preference.removeEventListener) preference.removeEventListener('change', notify)
    else preference.removeListener(notify)
    document.removeEventListener('visibilitychange', notify)
    connection?.removeEventListener?.('change', notify)
  }
}

function assetPath(file: string): string {
  const configured = process.env.NEXT_PUBLIC_MINIAPP_BASE_PATH
  const pathname = typeof window === 'undefined' ? '' : window.location.pathname
  const base = configured === undefined
    ? (pathname === '/mini-app' || pathname.startsWith('/mini-app/') ? '/mini-app' : '')
    : configured.replace(/\/$/, '')
  return base + '/seasonal/christmas/' + file
}

const ChristmasContext = createContext({ enabled: false, animate: false })

// Fixed, sparse positions prevent hydration differences and per-frame React work.
const snow = [
  [5, 15, 13, 17, -3, 18], [22, 38, 9, 21, -11, -12],
  [41, 9, 15, 19, -6, 24], [72, 32, 11, 23, -15, -18],
  [92, 20, 15, 18, -8, 12], [12, 72, 11, 25, -18, 19],
  [33, 54, 7, 18, -13, -10], [58, 60, 9, 26, -16, 16],
  [86, 66, 12, 22, -9, -18], [2, 45, 7, 20, -14, 14],
  [65, 87, 13, 24, -21, -11], [96, 91, 8, 19, -17, -20],
]

function ChristmasSnow() {
  return (
    <div className="christmas-snow" aria-hidden="true">
      {snow.map(([x, y, size, duration, delay, drift], index) => (
        <span key={index} className="christmas-flake" style={{
          '--flake-x': x + '%',
          '--flake-y': y + '%',
          '--flake-size': size + 'px',
          '--flake-duration': duration + 's',
          '--flake-delay': delay + 's',
          '--flake-drift': drift + 'px',
        } as CSSProperties}>{size > 10 ? '❄' : '·'}</span>
      ))}
    </div>
  )
}

export function ChristmasTheme({ enabled, children, className }: {
  enabled: boolean; children: ReactNode; className?: string
}) {
  const animate = useSyncExternalStore(
    enabled ? subscribeMotion : noSubscription,
    enabled ? motionAllowed : noMotion,
    noMotion,
  )
  return (
    <ChristmasContext.Provider value={{ enabled, animate: enabled && animate }}>
      <div className={className} data-christmas-theme={enabled ? 'on' : undefined}
        data-christmas-motion={enabled ? (animate ? 'on' : 'off') : undefined}>
        {children}
        {enabled && <ChristmasSnow />}
      </div>
    </ChristmasContext.Provider>
  )
}

function AnimatedMedia({ source, poster }: { source: string; poster: string }) {
  const [playing, setPlaying] = useState(false)
  return (
    <video src={source} poster={poster} muted loop playsInline autoPlay
      preload="none" tabIndex={-1} aria-hidden="true" disablePictureInPicture
      data-playing={playing} onPlaying={() => setPlaying(true)}
      onError={() => setPlaying(false)} />
  )
}

export function ChristmasMedia({ position }: { position: 'top' | 'bottom' }) {
  const { enabled, animate } = useContext(ChristmasContext)
  if (!enabled) return null
  const poster = assetPath('christmas-' + position + '.webp')
  return (
    <div className={'christmas-media christmas-media--' + position} aria-hidden="true">
      {/* An actual image underneath survives autoplay denial and decode failures. */}
      <img src={poster} alt="" draggable={false} decoding="async" />
      {animate && <AnimatedMedia source={assetPath('christmas-' + position + '.mp4')} poster={poster} />}
    </div>
  )
}
