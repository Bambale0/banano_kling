'use client'

import { useEffect, useState, type ReactNode } from 'react'
import { MiniAppLoader } from './mini-app-loader'
import { SharedAccountLinkPreview } from '@/components/shared-account-link-preview'
import { BrowserAccountWorkspace } from '@/components/browser-account-workspace'
import { VkNativeWorkspace } from '@/components/vk-native-workspace'
import { hasVkLaunchData, incomingAccountLink } from '@/lib/account-platform'
import { reportVkLaunchStage } from '@/lib/vk-launch-telemetry'
import {
  startAccountAppSession,
  stopAccountAppSession,
  type AccountPreviewAccess,
} from '@/lib/shared-account-api'

/** The VK host handles sign-in and returns fresh signed launch credentials. */
function VkLoginLink() {
  return <a
    className="block rounded-xl bg-primary px-4 py-3 text-center font-semibold text-primary-foreground"
    href="/mini-app/api/account-preview/vk-login"
    target="_top"
    rel="noreferrer"
  >
    Войти через ВКонтакте
  </a>
}

function VkAccountGate({ children }: { children: ReactNode }) {
  const [access, setAccess] = useState<AccountPreviewAccess | null>(null)
  const [message, setMessage] = useState('Подтверждаем вход…')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    reportVkLaunchStage('vk-session-start')
    startAccountAppSession(controller.signal).then(result => {
      if (controller.signal.aborted) return
      reportVkLaunchStage('vk-session-ok')
      setAccess(result)
    }).catch(error => {
      if (!controller.signal.aborted) {
        reportVkLaunchStage('vk-session-failed')
        setMessage(error instanceof Error ? error.message : 'Не удалось подтвердить вход.')
      }
    })
    return () => {
      controller.abort()
      // Invalidate even a pending /session response: its server-side token
      // must not resurrect the previous VK actor after unmount or retry.
      void stopAccountAppSession()
    }
  }, [retry])

  if (!access) {
    return <main className="mx-auto min-h-dvh w-full max-w-lg space-y-5 p-6">
      <p role="status">{message}</p>
      {message !== 'Подтверждаем вход…' && <VkLoginLink />}
    </main>
  }
  // A complete native VK adapter unlocks independent parity. Preserve the
  // separately verified, voluntary linked-TG legacy studio while feature
  // gates remain OFF; never infer either capability from a link alone.
  if (access.full_app_ready === true || access.legacy_linked_studio_available === true) return children

  // A VK-only visitor already has a working native VK bot. Telegram linking
  // is optional; never spoof Telegram identity or imply shared wallet funds.
  const communityId = access.vk_community_id
  const nativeBotUrl = Number.isSafeInteger(communityId) && Number(communityId) > 0
    ? `https://vk.com/im?sel=-${communityId}`
    : null

  return <main className="mx-auto min-h-dvh w-full max-w-[1180px] space-y-5 px-3 py-4 sm:px-4" aria-label="Студия ВКонтакте">
    <h1 className="text-xl font-semibold">Создавайте в ВКонтакте</h1>
    <p className="text-sm text-muted-foreground">
      Telegram не обязателен. Фото, видео, пополнение и ваши работы доступны в боте ВКонтакте.
      Единая Mini App станет доступна после подтверждения полной совместимости сервером.
    </p>
    <VkNativeWorkspace verifiedVkCommunityId={communityId} linkedTelegram={access.telegram_linked} />
    {nativeBotUrl
      ? <a className="block rounded-xl bg-primary px-4 py-3 text-center font-semibold text-primary-foreground"
          href={nativeBotUrl} target="_blank" rel="noopener noreferrer">
          Генерировать в боте ВКонтакте
        </a>
      : <p role="status" className="text-sm text-muted-foreground">
          Диалог с ботом сейчас недоступен по прямой ссылке. Вернитесь в сообщения сообщества ВКонтакте.
        </p>}
    <details className="rounded-xl border border-border p-4 mb-[calc(7rem+env(safe-area-inset-bottom))]" open={Boolean(incomingAccountLink())}>
      <summary className="cursor-pointer font-medium">Связать Telegram (необязательно)</summary>
      <p className="my-3 text-sm text-muted-foreground">
        Привязка аккаунтов добровольная. Средства из прежнего VK-бота автоматически не переносятся.
        Доступ к единой студии включается только после проверки её готовности.
      </p>
      <SharedAccountLinkPreview
        vkAppId={access.vk_app_id}
        telegramBotUsername={access.telegram_bot_username}
        onCommitted={() => {
          setAccess(null)
          setMessage('Открываем общую студию…')
          setRetry(value => value + 1)
        }}
      />
    </details>
  </main>
}

export function AccountPlatformEntry({ children }: { children: ReactNode }) {
  const [platform, setPlatform] = useState<'telegram' | 'vk' | 'vk-launch-required' | 'browser' | null>(null)
  const [telegramInvitation, setTelegramInvitation] = useState(false)
  useEffect(() => {
    const vkSigned = hasVkLaunchData()
    if (vkSigned) reportVkLaunchStage('vk-react-mounted')
    const webRequested = new URLSearchParams(window.location.search).get('web') === '1'
    // Real signed Telegram WebView always wins over a browser URL parameter.
    // This avoids regression of auto-open/initData while the shared actor
    // finances are still separated.
    // Cached browser_* / webstudio_* credentials are NOT a native WebView.
    // Only a live Telegram WebApp bridge or actual Telegram launch markers
    // outrank an explicit signed-browser route.
    const nativeLaunch = Boolean(window.Telegram?.WebApp?.initData)
      || /(?:^|[?&#])tgWebApp(?:Data|Version|Platform)=/.test(window.location.search + window.location.hash)
    setPlatform(vkSigned ? 'vk'
      : process.env.NEXT_PUBLIC_MINIAPP_PLATFORM === 'vk' ? 'vk-launch-required'
      : webRequested && !nativeLaunch ? 'browser' : 'telegram')
    if (!vkSigned && process.env.NEXT_PUBLIC_MINIAPP_PLATFORM !== 'vk') {
      setTelegramInvitation(Boolean(incomingAccountLink()))
    }
  }, [])
  // Do not mount the shared application store before VK authentication finishes.
  // The first HTML response must also be useful when an older VK WebView fails
  // to execute/hydrate the JS bundle. Returning null here produces an indefinite
  // white screen with no way back to VK.
  if (platform === null) {
    if (process.env.NEXT_PUBLIC_MINIAPP_PLATFORM !== 'vk') return <MiniAppLoader />
    return <main className="mx-auto min-h-dvh w-full max-w-lg space-y-5 p-6" aria-label="Загрузка ВКонтакте">
      <h1 className="text-xl font-semibold">Открываем приложение ВКонтакте…</h1>
      <p role="status" className="text-sm text-muted-foreground">
        Если этот экран не меняется, откройте приложение из ВКонтакте ещё раз.
        Telegram для входа не нужен.
      </p>
      <VkLoginLink />
    </main>
  }
  if (platform === 'vk-launch-required') {
    return <main className="mx-auto min-h-dvh w-full max-w-lg space-y-5 p-6" aria-label="Вход через ВКонтакте">
      <h1 className="text-xl font-semibold">Вход в NEUROMIX</h1>
      <p className="text-sm text-muted-foreground">
        Войдите через ВКонтакте, чтобы открыть Mini App. Если вы ещё не авторизованы в ВК,
        он предложит войти в аккаунт. Telegram привязывать не нужно.
      </p>
      <VkLoginLink />
    </main>
  }
  if (platform === 'browser') return <BrowserAccountWorkspace />
  if (platform === 'telegram' && telegramInvitation) {
    return <main className="mx-auto min-h-dvh w-full max-w-lg space-y-4 p-4" aria-label="Подтверждение Telegram">
      <h1 className="text-xl font-semibold">Привязка Telegram и ВКонтакте</h1>
      <SharedAccountLinkPreview vkAppId={null} onCommitted={() => setTelegramInvitation(false)} />
    </main>
  }
  return platform === 'vk' ? <VkAccountGate>{children}</VkAccountGate> : children
}
