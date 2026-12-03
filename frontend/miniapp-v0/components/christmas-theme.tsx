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

export function christmasAssetPath(file: string): string {
  const configured = process.env.NEXT_PUBLIC_MINIAPP_BASE_PATH
  const pathname = typeof window === 'undefined' ? '' : window.location.pathname
  const base = configured === undefined
    ? (pathname === '/mini-app' || pathname.startsWith('/mini-app/') ? '/mini-app' : '')
    : configured.replace(/\/$/, '')
  return base + '/seasonal/christmas/' + file
}

const ChristmasContext = createContext({ enabled: false, animate: false })

// Deterministic positions and timings: no random hydration or per-frame React work.
const snow = [
  [8, 14, 32, 12, -3, 18],
  [45, 43, 8, 19, -14, -23],
  [82, 72, 10, 26, -25, 28],
  [21, 7, 28, 16, -13, -33],
  [58, 36, 14, 23, -24, 38],
  [95, 65, 36, 13, -12, -43],
  [34, 94, 26, 20, -23, 18],
  [71, 29, 10, 27, -11, -23],
  [10, 58, 12, 17, -22, 28],
  [47, 87, 24, 24, -10, -33],
  [84, 22, 40, 14, -21, 38],
  [23, 51, 8, 21, -9, -43],
  [60, 80, 22, 28, -20, 18],
  [97, 15, 12, 18, -8, -23],
  [36, 44, 14, 25, -19, 28],
  [73, 73, 44, 15, -7, -33],
  [12, 8, 8, 22, -18, 38],
  [49, 37, 10, 12, -6, -43],
  [86, 66, 26, 19, -17, 18],
  [25, 95, 14, 26, -5, -23],
  [62, 30, 32, 16, -16, 28],
  [1, 59, 24, 23, -4, -33],
  [38, 88, 10, 13, -15, 38],
  [75, 23, 12, 20, -3, -43],
  [14, 52, 22, 27, -14, 18],
  [51, 81, 36, 17, -25, -23],
  [88, 16, 8, 24, -13, 28],
  [27, 45, 28, 14, -24, -33],
  [64, 74, 12, 21, -12, 38],
  [3, 9, 14, 28, -23, -43],
  [40, 38, 40, 18, -11, 18],
  [77, 67, 8, 25, -22, -23],
  [21, 96, 10, 15, -10, 28],
  [58, 31, 24, 22, -21, -33],
  [95, 60, 14, 12, -9, 38],
  [34, 89, 44, 19, -20, -43],
  [71, 24, 22, 26, -8, 18],
  [10, 53, 10, 16, -19, -23],
  [47, 82, 12, 23, -7, 28],
  [84, 17, 28, 13, -18, -33],
  [23, 46, 32, 20, -6, 38],
  [60, 75, 8, 27, -17, -43],
  [97, 10, 26, 17, -5, 18],
  [36, 39, 12, 24, -16, -23],
  [73, 68, 14, 14, -4, 28],
  [12, 3, 36, 21, -15, -33],
  [49, 32, 8, 28, -3, 38],
  [86, 61, 10, 18, -14, -43],
  [25, 90, 22, 25, -25, 18],
  [62, 25, 14, 15, -13, -23],
  [1, 54, 40, 22, -24, 28],
  [38, 83, 28, 12, -12, -33],
  [75, 18, 10, 19, -23, 38],
  [14, 47, 12, 26, -11, -43],
  [51, 76, 26, 16, -22, 18],
  [88, 11, 44, 23, -10, -23],
  [27, 40, 8, 13, -21, 28],
  [64, 69, 24, 20, -9, -33],
  [3, 4, 12, 27, -20, 38],
  [40, 33, 14, 17, -8, -43],
  [77, 62, 32, 24, -19, 18],
  [16, 91, 8, 14, -7, -23],
  [53, 26, 10, 21, -18, 28],
  [90, 55, 28, 28, -6, -33],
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
          '--flake-opacity': size >= 20 ? '.72' : '.55',
        } as CSSProperties}>{size >= 20 ? '❄' : size >= 12 ? '✧' : '•'}</span>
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
  const poster = christmasAssetPath('christmas-' + position + '.webp')
  return (
    <div className={'christmas-media christmas-media--' + position} aria-hidden="true">
      {/* An actual image underneath survives autoplay denial and decode failures. */}
      <img src={poster} alt="" draggable={false} decoding="async" />
      {animate && <AnimatedMedia source={christmasAssetPath('christmas-' + position + '.mp4')} poster={poster} />}
    </div>
  )
}

/** Lightweight vector ornaments, mounted only within the enabled theme. */
export function ChristmasGarland({ position }: { position: 'header' | 'nav' }) {
  const { enabled } = useContext(ChristmasContext)
  if (!enabled) return null
  return (
    <svg className={'christmas-garland christmas-garland--' + position}
      viewBox="0 0 480 36" preserveAspectRatio="none" aria-hidden="true" focusable="false">
      <path d="M0 3 Q40 31 80 3 Q120 31 160 3 Q200 31 240 3 Q280 31 320 3 Q360 31 400 3 Q440 31 480 3"
        fill="none" stroke="#9e7439" strokeWidth="1.4" />
      {Array.from({ length: 24 }, (_, i) => {
        const x = 10 + i * 20
        const t = (x % 80) / 80
        const y = 3 + 56 * t * (1 - t)
        return <g key={i} className="christmas-bulb" style={{ animationDelay: -(i % 5) * 0.6 + 's' }}>
          <circle cx={x} cy={y + 3} r="5" fill="#ffb629" opacity=".22" />
          <circle cx={x} cy={y + 3} r="2" fill={i % 4 === 0 ? '#fff7d1' : '#ffc15b'} />
        </g>
      })}
    </svg>
  )
}

export function ChristmasBow({ className = '' }: { className?: string }) {
  const { enabled } = useContext(ChristmasContext)
  if (!enabled) return null
  return <svg className={'christmas-bow ' + className} viewBox="0 0 66 44" aria-hidden="true" focusable="false">
    <path d="M28 20 18 42 32 34 39 42 38 20" fill="#a92622" stroke="#e9b65b" strokeWidth=".8" />
    <path d="M33 17 C16 -2 1 -3 3 12 S17 29 31 20 M33 17 C50 -2 65 -3 63 12 S49 29 35 20"
      fill="#b82329" stroke="#f5c46a" strokeWidth="1.4" />
    <path d="M7 6 Q19 7 28 17 M59 6 Q47 7 38 17" fill="none" stroke="#f56d61" strokeWidth="2" />
    <rect x="28" y="12" width="10" height="13" rx="3" fill="#edb65f" stroke="#fff1b2" />
  </svg>
}

export function ChristmasHat() {
  const { enabled } = useContext(ChristmasContext)
  if (!enabled) return null
  return <svg className="christmas-hat" viewBox="0 0 56 48" aria-hidden="true" focusable="false">
    <path d="M10 31 C12 9 23 0 37 4 Q50 7 50 24 L42 23 Q40 14 35 16 L41 34Z" fill="#bd252c" stroke="#ff716c" strokeWidth="1.3" />
    <path d="M8 28 Q24 22 42 28 L44 35 Q28 32 9 37Z" fill="#f3f5fa" stroke="#c7d7e2" strokeWidth="1.5" />
    <circle cx="49" cy="25" r="6" fill="#fff" stroke="#d4e0ea" />
  </svg>
}
