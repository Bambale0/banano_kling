'use client'

import { isHiddenImageModel } from '@/lib/hidden-image-models'

import { createContext, useContext, useState, useCallback, useEffect, useEffectEvent, useRef, type ReactNode } from 'react'
import type { AppState, BootstrapResponse, FeedDeepLink, FeedItem, PromptItem, PromptPreset, SavedReference, ScenarioType, Task, TaskDetail, UploadedFile, VideoPromptPreset, WorkspacePanel } from './types'
import { mockAppState, mockImageModels, mockVideoModels } from './mock-data'
import { MiniAppApiError, bootstrapApp, fetchFeedItem, fetchPromptDetail, fetchTaskDetail, getInitData, getStartParamFallback, hasTelegramInitData, waitForTelegramInitData } from './api'
import { genjutsuRecipeStartParam, parseMiniAppStartParam, startParamFromLocation } from './start-params'
import { isVideoTrendItem, isWanTrendItem, resolveTrendSettings } from './trend-settings'
import { genjutsuCall, openGenjutsu } from './genjutsu-api'
import { hydrateSeedance25IdentityPreset } from './seedance25-repeat'
import { getPendingVideoTaskIds } from './video-repeat-pending'
import { ASTRO_TAB_ID, isAstroVisible } from './astro-access'
import { WebPaymentHandoff } from '@/components/web-payment-handoff'
import { rememberSeasonalBootstrap } from './seasonal-launch'
import { currentAccountPlatform } from './account-platform'

export interface BalanceRequest {
  nativeStars?: boolean
  provider?: string
  promoCode?: string
  packageId?: string
  requiredCredits?: number
  reason?: 'video-repeat'
}

interface AppContextType {
  state: AppState
  selectedTask: Task | null
  taskDetail: TaskDetail | null
  isTaskDetailOpen: boolean
  isBalanceOpen: boolean
  balanceRequest: BalanceRequest | null
  activeWorkspace: WorkspacePanel | null
  feedDeepLink: FeedDeepLink | null
  promptPreset: PromptPreset | null
  videoPromptPreset: VideoPromptPreset | null
  trendToRun: PromptItem | null
  viewedProfileCode: string | null
  activeTab: number
  setActiveTab: (tab: number) => void
  openProfile: (referralCode?: string | null) => void
  selectTask: (task: Task | null) => void
  closeTaskDetail: () => void
  openBalance: (request?: BalanceRequest) => void
  closeBalance: () => void
  openWorkspace: (panel: WorkspacePanel) => void
  closeWorkspace: () => void
  consumeFeedDeepLink: () => void
  refreshTasks: () => Promise<void>
  refreshBalance: () => Promise<void>
  refreshTelegramChatAccess: (signal: AbortSignal) => Promise<boolean>
  setCredits: (amount: number) => void
  addTask: (task: Task) => void
  updateTask: (taskId: string, patch: Partial<TaskDetail>) => void
  setTaskDetail: (detail: TaskDetail | null) => void
  addSavedReference: (file: UploadedFile) => void
  setPromptPreset: (preset: PromptPreset | null) => void
  setVideoPromptPreset: (preset: VideoPromptPreset | null) => void
  setTrendToRun: (trend: PromptItem | null) => void
}

const AppContext = createContext<AppContextType | null>(null)

const imageModelDefaults = new Map(mockImageModels.map((model) => [model.id, model]))
const videoModelDefaults = new Map(mockVideoModels.map((model) => [model.id, model]))
const telegramLockedMessage = 'Откройте Mini App через Telegram. В обычном браузере генерации и история не запускаются.'
const videoScenarios = new Set<ScenarioType>(['text', 'imgtxt', 'video', 'avatar', 'audio', 'character'])

function normalizeVideoScenario(value?: string | null): ScenarioType {
  return videoScenarios.has(value as ScenarioType) ? (value as ScenarioType) : 'text'
}

function createLockedState(message: string | null = telegramLockedMessage, isLoading = false): AppState {
  return {
    ...mockAppState,
    mode: 'locked',
    isLoading,
    error: message,
    user: {
      firstName: 'Telegram',
      lastName: '',
      username: '',
      photoUrl: '',
      referralCode: '',
      profileLink: '',
      referralLink: '',
      channelUrl: '',
      promptRepeatBalanceRub: 0,
      promptRepeatTotalRub: 0,
      botUsername: '',
      telegramChatAvailable: true,
      telegramBotStartRequired: false,
      credits: 0,
      isAdmin: false,
    },
    imageModels: [],
    videoModels: [],
    recentTasks: [],
    savedReferences: [],
    paymentPackages: mockAppState.paymentPackages,
    lastSync: null,
  }
}

function getErrorMessage(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback
}

function normalizeImageModels(models: BootstrapResponse['image_models']) {
  return models.map((model) => {
    const fallback = imageModelDefaults.get(model.id)
    if (!fallback) return model
    return {
      ...fallback,
      ...model,
      ratios: model.ratios?.length ? model.ratios : fallback.ratios,
      qualities: model.qualities ?? fallback.qualities,
      quality_costs:
        model.quality_costs && Object.keys(model.quality_costs).length
          ? model.quality_costs
          : fallback.quality_costs,
      supports_nsfw_checker:
        model.supports_nsfw_checker ?? fallback.supports_nsfw_checker,
      supports_nsfw_mode:
        model.supports_nsfw_mode ?? fallback.supports_nsfw_mode,
    }
  })
}

function normalizeVideoModels(models: BootstrapResponse['video_models']) {
  return models.map((model) => {
    const fallback = videoModelDefaults.get(model.id)
    if (!fallback) return model
    return {
      ...fallback,
      ...model,
      ratios: model.ratios?.length ? model.ratios : fallback.ratios,
      durations: model.durations?.length ? model.durations : fallback.durations,
      supports: model.supports?.length ? model.supports : fallback.supports,
      costs: Object.keys(model.costs || {}).length ? model.costs : fallback.costs,
      quality_costs:
        model.quality_costs && Object.keys(model.quality_costs).length
          ? model.quality_costs
          : fallback.quality_costs,
    }
  })
}

function toUploadedReference(reference: SavedReference): UploadedFile {
  return {
    id: `saved_${reference.id}`,
    name: reference.filename || `reference_${reference.id}`,
    url: reference.url,
    type: reference.kind,
    size: 0,
    saved_reference_id: reference.id,
    created_at: reference.created_at || null,
    source: reference.source,
  }
}

function feedReferenceToUploadedFile(url: string, index: number, type: 'image' | 'video' = 'image'): UploadedFile {
  const cleanUrl = String(url || '').trim()
  const urlParts = cleanUrl.split('/')
  const rawName = urlParts[urlParts.length - 1] || `reference_${index + 1}.jpg`
  return {
    id: `feed_ref_${index}_${rawName}`,
    name: `Реф ${index + 1}`,
    url: cleanUrl,
    type,
    size: 0,
    source: 'feed-remix',
  }
}

export function AppProvider({ children }: { children: ReactNode }) {
  const chatAccessRevision = useRef(0)
  const [state, setState] = useState<AppState>(() => createLockedState(null, true))
  const [selectedTask, setSelectedTask] = useState<Task | null>(null)
  const [taskDetail, setTaskDetail] = useState<TaskDetail | null>(null)
  const [isTaskDetailOpen, setIsTaskDetailOpen] = useState(false)
  const [isBalanceOpen, setIsBalanceOpen] = useState(false)
  const [balanceRequest, setBalanceRequest] = useState<BalanceRequest | null>(null)
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspacePanel | null>(null)
  const [feedDeepLink, setFeedDeepLink] = useState<FeedDeepLink | null>(null)
  const [promptPreset, setPromptPreset] = useState<PromptPreset | null>(null)
  const [videoPromptPreset, setVideoPromptPreset] = useState<VideoPromptPreset | null>(null)
  const [trendToRun, setTrendToRun] = useState<PromptItem | null>(null)
  const [viewedProfileCode, setViewedProfileCode] = useState<string | null>(null)
  const [activeTab, setActiveTabState] = useState(1)
  const pollRef = useRef<number | null>(null)
  const handledStartParamRef = useRef<string | null>(null)
  const pendingStartParamRef = useRef<string | null>(null)
  const startNavigationVersionRef = useRef(0)
  const [historyLocation, setHistoryLocation] = useState<{ search: string; hash: string } | null>(null)
  const cancelStartNavigation = useCallback(() => {
    setState(previous => previous.error ? { ...previous, error: null } : previous)
    startNavigationVersionRef.current += 1
    if (pendingStartParamRef.current) handledStartParamRef.current = pendingStartParamRef.current
    pendingStartParamRef.current = null
  }, [])

  useEffect(() => {
    const navigate = (event: Event) => {
      const { search, hash } = window.location
      const nextStart = startParamFromLocation(search, hash)
      // Telegram SDK may strip its launch hash during initialization. That is
      // not a user navigation and must not discard the captured deep link.
      if (event.type === 'hashchange' && !nextStart && !genjutsuRecipeStartParam('', search)) return
      cancelStartNavigation()
      handledStartParamRef.current = null
      setFeedDeepLink(null)
      window.dispatchEvent(new Event('banano:feed-preview-close'))
      window.dispatchEvent(new Event('genjutsu:history-navigation'))
      setHistoryLocation({ search: window.location.search, hash: window.location.hash })
    }
    window.addEventListener('popstate', navigate)
    window.addEventListener('hashchange', navigate)
    window.addEventListener('genjutsu:open', cancelStartNavigation)
    return () => {
      window.removeEventListener('popstate', navigate)
      window.removeEventListener('hashchange', navigate)
      window.removeEventListener('genjutsu:open', cancelStartNavigation)
    }
  }, [cancelStartNavigation])

  const applyTaskDetail = useCallback((detail: TaskDetail | null) => {
    setTaskDetail(detail)
  }, [])

  const applyBootstrap = useCallback((data: BootstrapResponse, accessRevision: number) => {
    if (currentAccountPlatform() !== 'vk' && typeof data.christmas_theme_enabled === 'boolean') {
      rememberSeasonalBootstrap(data.christmas_theme_enabled)
    }
    if (data.is_admin !== true && data.astro_facts_enabled !== true) {
      setActiveTabState(current => current === ASTRO_TAB_ID ? 0 : current)
    }
    setSelectedTask((current) => {
      if (!current) return current
      const fresh = data.recent_tasks.find((task) => task.task_id === current.task_id)
      return fresh ? { ...current, ...fresh } : current
    })
    setTaskDetail((current) => {
      if (!current) return current
      const fresh = data.recent_tasks.find((task) => task.task_id === current.task_id)
      return fresh ? { ...current, ...fresh } : current
    })
    setState(prev => ({
      mode: 'live',
      christmasThemeEnabled: data.christmas_theme_enabled === true,
      isLoading: false,
      error: null,
      user: {
        telegramId: data.telegram_id,
        firstName: data.first_name || 'Пользователь',
        lastName: data.last_name || '',
        username: data.telegram_username || '',
        photoUrl: data.photo_url || '',
        referralCode: data.referral_code || '',
        profileLink: data.profile_link || '',
        referralLink: data.referral_link || '',
        channelUrl: data.channel_url || '',
        promptRepeatBalanceRub: data.prompt_repeat_balance_rub || 0,
        promptRepeatTotalRub: data.prompt_repeat_total_rub || 0,
        botUsername: data.bot_username || '',
        supportContact: data.support_contact || '',
        telegramChatAvailable: accessRevision === chatAccessRevision.current
          ? data.telegram_chat_available ?? prev.user.telegramChatAvailable
          : prev.user.telegramChatAvailable,
        telegramBotStartRequired: accessRevision === chatAccessRevision.current
          ? data.telegram_bot_start_required === true
          : prev.user.telegramBotStartRequired,
        credits: data.credits,
        isAdmin: data.is_admin,
        astroFactsEnabled: data.astro_facts_enabled === true,
      },
      imageModels: normalizeImageModels(data.image_models),
      videoModels: normalizeVideoModels(data.video_models),
      recentTasks: data.recent_tasks,
      savedReferences: (data.saved_references || []).map(toUploadedReference),
      paymentPackages: data.payment_packages ?? [],
      lastSync: new Date(),
    }))
  }, [])

  const applyLockedState = useCallback((message: string | null = telegramLockedMessage) => {
    setSelectedTask(null)
    setTaskDetail(null)
    setIsTaskDetailOpen(false)
    setFeedDeepLink(null)
    setPromptPreset(null)
    setVideoPromptPreset(null)
    setTrendToRun(null)
    setViewedProfileCode(null)
    setActiveTabState(5)
    setState(createLockedState(message, false))
  }, [])

  const applyBootstrapErrorState = useCallback((message: string) => {
    setState(prev => ({
      ...(prev.mode === 'live' ? prev : createLockedState(message, false)),
      isLoading: false,
      error: message,
      user: {
        ...prev.user,
        credits: prev.mode === 'live' ? prev.user.credits : 0,
      },
      recentTasks: prev.mode === 'live' ? prev.recentTasks : [],
      savedReferences: prev.mode === 'live' ? prev.savedReferences : [],
      // Never show demo prices in an authenticated session after a failed refresh.
      paymentPackages: prev.mode === 'live' ? prev.paymentPackages : [],
      lastSync: prev.mode === 'live' ? prev.lastSync : null,
    }))
  }, [])

  const selectTask = useCallback((task: Task | null) => {
    cancelStartNavigation()
    setSelectedTask(task)
    if (task) {
      setIsTaskDetailOpen(true)
      if (hasTelegramInitData()) {
        fetchTaskDetail(task.task_id)
          .then((detail) => applyTaskDetail(detail))
          .catch(() => {
            applyTaskDetail({
              ...task,
              prompt: task.prompt_preview,
            })
          })
      } else {
        applyTaskDetail({
          ...task,
          prompt: task.prompt_preview,
        })
      }
    } else {
      applyTaskDetail(null)
      setIsTaskDetailOpen(false)
    }
  }, [applyTaskDetail, cancelStartNavigation])

  const closeTaskDetail = useCallback(() => {
    setIsTaskDetailOpen(false)
    setTimeout(() => {
      setSelectedTask(null)
      applyTaskDetail(null)
    }, 300)
  }, [applyTaskDetail])

  const openBalance = useCallback((request?: BalanceRequest) => {
    cancelStartNavigation()
    setBalanceRequest(request ?? null)
    setIsBalanceOpen(true)
  }, [cancelStartNavigation])

  const paymentIntentConsumed = useRef(false)
  useEffect(() => {
    if (state.mode !== 'live' || paymentIntentConsumed.current) return
    const query = new URLSearchParams(window.location.search)
    const start = new URLSearchParams(getInitData()).get('start_param') || getStartParamFallback()
    const intent = query.get('intent') || start
    if (!['topup', 'balance', 'wallet', 'payment', 'stars'].includes(intent || '')) return
    paymentIntentConsumed.current = true
    const required = Number(query.get('required_credits'))
    openBalance({ packageId: query.get('package_id') || undefined,
      provider: query.get('provider') || undefined, promoCode: query.get('promo_code') || undefined,
      nativeStars: intent === 'stars',
      requiredCredits: Number.isFinite(required) && required > 0 ? required : undefined })
    // Keep intent until authentication/bootstrap succeeds; never create a charge automatically.
    for (const key of ['intent', 'package_id', 'provider', 'required_credits', 'promo_code']) query.delete(key)
    window.history.replaceState(null, '', window.location.pathname + (query.size ? `?${query}` : '') + window.location.hash)
  }, [state.mode, openBalance])

  const closeBalance = useCallback(() => {
    setIsBalanceOpen(false)
    setBalanceRequest(null)
  }, [])

  const openWorkspace = useCallback((panel: WorkspacePanel) => {
    cancelStartNavigation()
    setActiveWorkspace(panel)
  }, [cancelStartNavigation])

  const closeWorkspace = useCallback(() => {
    setActiveWorkspace(null)
  }, [])

  const consumeFeedDeepLink = useCallback(() => {
    setFeedDeepLink(null)
  }, [])

  const setActiveTab = useCallback((tab: number) => {
    if (tab === ASTRO_TAB_ID && !isAstroVisible(state)) return
    cancelStartNavigation()
    setFeedDeepLink(null)
    if (tab === 7) {
      setViewedProfileCode(null)
    }
    setActiveTabState(tab)
  }, [cancelStartNavigation, state.mode, state.user.isAdmin, state.user.astroFactsEnabled])

  const openProfile = useCallback((referralCode?: string | null) => {
    cancelStartNavigation()
    const code = String(referralCode || '').trim().toUpperCase()
    setViewedProfileCode(code || null)
    setActiveTabState(7)
  }, [cancelStartNavigation])

  // Capability-only verification must not unmount generation forms or replace drafts.
  const refreshTelegramChatAccess = useCallback(async (signal: AbortSignal) => {
    const data = await bootstrapApp(signal)
    if (signal.aborted) throw new DOMException('Check cancelled', 'AbortError')
    const available = data.telegram_chat_available === true
    chatAccessRevision.current += 1
    setState(prev => ({
      ...prev,
      user: { ...prev.user, telegramChatAvailable: available, telegramBotStartRequired: data.telegram_bot_start_required === true },
    }))
    return available
  }, [])

  // Keep the composer and reference selections mounted while reconciling a
  // successful checkout: refreshTasks() intentionally sets global isLoading.
  const refreshBalance = useCallback(async () => {
    if (!getInitData()) throw new Error('Откройте Mini App из Telegram, чтобы обновить баланс.')
    // An access grant may complete while this request is in flight.
    const accessRevision = chatAccessRevision.current
    const data = await bootstrapApp()
    applyBootstrap(data, accessRevision)
  }, [applyBootstrap])

  const refreshTasks = useCallback(async () => {
    setState(prev => ({ ...prev, isLoading: true, error: null }))
    const hasInitData = hasTelegramInitData() || await waitForTelegramInitData(5000)
    if (!hasInitData) {
      applyLockedState('Telegram не передал данные входа. Закройте окно и откройте Mini App заново из Telegram.')
      return
    }
    try {
      const accessRevision = chatAccessRevision.current
      const data = await bootstrapApp()
      applyBootstrap(data, accessRevision)
    } catch (error) {
      if (error instanceof MiniAppApiError && error.code === 'telegram_session_expired') {
        applyLockedState(error.message)
        return
      }
      applyBootstrapErrorState('Не удалось обновить данные прямо сейчас. Показываю только подтверждённые данные без демо-подстановок.')
    }
  }, [applyBootstrap, applyBootstrapErrorState, applyLockedState])

  const applyFeedRemix = useCallback(async (item: FeedItem, isCurrent: () => boolean) => {
    if (item.gen_type !== 'video' && isHiddenImageModel(item.model)) {
      throw new Error('Модель этой публикации скрыта.')
    }
    if (item.gen_type === 'video') {
      const modelExists = state.videoModels.some((model) => model.id === item.model)
      if (item.model === 'happywan' || item.model === 'happywan_prime') {
        if (!isCurrent()) return
        if (!modelExists) throw new Error('Модель этой публикации сейчас недоступна.')
        setVideoPromptPreset({
          title: 'Повторить HappyWan из ссылки', prompt: '', model: item.model,
          scenario: 'video', ratio: item.aspect_ratio || '16:9', sourceFeedGenId: item.id,
        })
        setActiveTabState(2)
        return
      }
      const imageReferences = item.references_hidden ? [] : (item.reference_images || []).map((url, index) => feedReferenceToUploadedFile(url, index))
      const videoReferences = item.references_hidden ? [] : (item.reference_videos || []).map((url, index) => feedReferenceToUploadedFile(url, index, 'video'))
      const scenario = imageReferences.length
        ? 'imgtxt'
        : videoReferences.length
          ? 'video'
          : normalizeVideoScenario(item.scenario)
      const preset = await hydrateSeedance25IdentityPreset(item, {
        title: 'Повторить видео из ссылки',
        prompt: item.prompt || '',
        model: modelExists ? item.model : state.videoModels[0]?.id || 'v3_pro',
        scenario,
        ratio: item.aspect_ratio || '16:9',
        duration: item.duration || 5,
        sourceFeedGenId: item.id,
        repeatUserFields: item.repeat_user_fields,
        promptHidden: item.prompt_hidden,
        initialStartImage: scenario === 'imgtxt' ? imageReferences.slice(0, 1) : [],
        initialPhotoReferences: scenario === 'imgtxt' ? imageReferences.slice(1) : imageReferences,
        initialVideoReferences: videoReferences,
      })
      if (!isCurrent()) return
      setVideoPromptPreset(preset)
      setActiveTabState(2)
      return
    }

    const modelExists = state.imageModels.some((model) => model.id === item.model)
    setPromptPreset({
      promptId: null,
      title: 'Повторить публикацию из ссылки',
      prompt: item.prompt || '',
      model: modelExists ? item.model : state.imageModels[0]?.id || 'banana_pro',
      ratio: item.aspect_ratio || '1:1',
      sourceFeedGenId: item.id,
      repeatUserFields: item.repeat_user_fields,
      promptHidden: item.prompt_hidden,
      imageRepeatSourceSlotCount: item.image_repeat_source_slot_count,
      imageRepeatReferencePermission: item.reference_permission,
      initialReferences: item.is_mine && !item.references_hidden
        ? (item.reference_images || []).map((url, index) => feedReferenceToUploadedFile(url, index))
        : [],
    })
    setActiveTabState(1)
  }, [state.imageModels, state.videoModels])

  useEffect(() => {
    if (state.mode !== 'live' || state.isLoading) return

    // After Back/Forward use the actual location, not Telegram's immutable
    // launch snapshot; otherwise an old recipe link can resurrect its form.
    const startParam = historyLocation
      ? startParamFromLocation(historyLocation.search, historyLocation.hash)
      // The explicit current URL is this WebView's navigation request.
      // Telegram's immutable initDataUnsafe.start_param can still describe an
      // older launch, and must not redirect a new remix link into Photo/Trends.
      // This preference is for navigation only: backend attribution/auth still
      // use signed initData and keep their existing trust boundary.
      : (startParamFromLocation(window.location.search, window.location.hash) || getStartParamFallback())
    const rawStartParam = genjutsuRecipeStartParam(startParam, historyLocation?.search ?? window.location.search) || startParam
    if (!rawStartParam || handledStartParamRef.current === rawStartParam) return

    const target = parseMiniAppStartParam(rawStartParam)
    if (!target) {
      handledStartParamRef.current = rawStartParam
      return
    }
    const startTarget = target

    let cancelled = false
    const navigationVersion = ++startNavigationVersionRef.current
    pendingStartParamRef.current = rawStartParam
    const isCurrent = () => !cancelled && navigationVersion === startNavigationVersionRef.current
    async function routeStartParam() {
      try {
        if (startTarget.kind === 'ref') {
          setActiveTabState(5)
          return
        }

        if (startTarget.kind === 'profile') {
          openProfile(startTarget.referralCode)
          return
        }

        if (startTarget.kind === 'feed' || startTarget.kind === 'remix' || startTarget.kind === 'genjutsu_recipe') {
          const item = startTarget.kind === 'genjutsu_recipe'
            ? (await genjutsuCall<{ card: FeedItem | null }>('recipe_preview', { recipe_id: startTarget.recipeId })).card
            : await (startTarget.kind === 'remix'
              ? fetchFeedItem(startTarget.genId, true) : fetchFeedItem(startTarget.genId))
          if (!isCurrent()) return
          if (item === null && startTarget.kind === 'genjutsu_recipe') {
            openGenjutsu({ recipe_id: startTarget.recipeId })
            return
          }
          if (!item?.id) throw new Error('Публикация недоступна. Обновите ссылку.')
          // Telegram's "Repeat in Genjutsu" button must launch the saved
          // server-side recipe. Never convert a private Genjutsu publication
          // to a generic video repeat: that loses its protected inputs/model.
          if (startTarget.kind === 'remix' && item.model === 'genjutsu') {
            const recipeId = String(item.genjutsu_recipe_id || '')
            if (!/^[a-f0-9]{32}$/.test(recipeId)) {
              throw new Error('Для этой публикации повтор Genjutsu недоступен.')
            }
            openGenjutsu({ recipe_id: recipeId })
            return
          }
          if (startTarget.kind === 'remix' && item.model !== 'genjutsu' && !item.genjutsu_recipe_id) {
            if (item.image_repeat_unavailable_reason) throw new Error(item.image_repeat_unavailable_reason)
            await applyFeedRemix(item, isCurrent)
            return
          }
          setFeedDeepLink({ item, action: 'preview' })
          if (item.publication_scope === 'profile') {
            setViewedProfileCode(String(item.author_referral_code || '').trim().toUpperCase() || null)
            setActiveTabState(7)
          } else {
            setActiveTabState(4)
          }
          return
        }

        if (startTarget.kind === 'prompt') {
          const prompt = await fetchPromptDetail(startTarget.promptId)
          if (!isCurrent()) return
          if (isHiddenImageModel(prompt.generation_settings?.model || prompt.model)) {
            throw new Error('Модель этой публикации скрыта.')
          }
          const isTrend = (prompt.tags || []).some(
            (tag) => String(tag).toLowerCase() === 'trend',
          )
          const isVideoTrend = isVideoTrendItem(prompt, state.videoModels)
          const genjutsuRecipeId = prompt.generation_settings?.genjutsu_recipe_id

          if (genjutsuRecipeId) {
            setActiveTabState(5)
            openGenjutsu({ recipe_id: genjutsuRecipeId })
            return
          }

          if (isTrend && isWanTrendItem(prompt)) {
            setTrendToRun(prompt)
            setActiveTabState(5)
            return
          }

          if (isVideoTrend) {
            const settings = resolveTrendSettings(
              prompt,
              state.imageModels,
              state.videoModels,
            )
            setVideoPromptPreset({
              title: prompt.title,
              prompt: prompt.prompt_text,
              model: settings.model || state.videoModels[0]?.id || 'v3_pro',
              scenario: normalizeVideoScenario(settings.scenario),
              ratio: settings.ratio || '16:9',
              duration: settings.duration || undefined,
            })
            setActiveTabState(2)
            return
          }

          if (isTrend) {
            setTrendToRun(prompt)
            setActiveTabState(5)
            return
          }

          setPromptPreset({
            promptId: prompt.id,
            title: prompt.title,
            prompt: prompt.prompt_text,
            model: prompt.model,
          })
          setActiveTabState(1)
          return
        }

        if (startTarget.kind === 'task') {
          const detail = await fetchTaskDetail(startTarget.taskId)
          if (!isCurrent()) return
          setSelectedTask(detail)
          setTaskDetail(detail)
          setIsTaskDetailOpen(true)
        }
      } catch (error) {
        if (isCurrent()) {
          setState(prev => ({
            ...prev,
            error: getErrorMessage(error, 'Не удалось открыть ссылку Mini App.'),
          }))
        }
      } finally {
        if (isCurrent()) {
          handledStartParamRef.current = rawStartParam
          pendingStartParamRef.current = null
        }
      }
    }

    routeStartParam()
    return () => {
      cancelled = true
    }
  }, [applyFeedRemix, historyLocation, openProfile, state.imageModels, state.isLoading, state.mode, state.videoModels])

  const setCredits = useCallback((amount: number) => {
    setState(prev => ({
      ...prev,
      user: {
        ...prev.user,
        credits: amount,
      },
    }))
  }, [])

  const addTask = useCallback((task: Task) => {
    setState(prev => ({
      ...prev,
      recentTasks: [task, ...prev.recentTasks],
    }))
  }, [])

  const updateTask = useCallback((taskId: string, patch: Partial<TaskDetail>) => {
    setState(prev => ({
      ...prev,
      recentTasks: prev.recentTasks.map(task =>
        task.task_id === taskId ? { ...task, ...patch } : task
      ),
    }))
    setSelectedTask(prev => (prev?.task_id === taskId ? { ...prev, ...patch } : prev))
    setTaskDetail(prev => (prev?.task_id === taskId ? { ...prev, ...patch } : prev))
  }, [])

  const addSavedReference = useCallback((file: UploadedFile) => {
    if (!file.url || !file.type) return
    setState(prev => {
      const exists = prev.savedReferences.some(item => item.url === file.url)
      if (exists) {
        return prev
      }
      return {
        ...prev,
        savedReferences: [
          {
            ...file,
            id: file.saved_reference_id ? `saved_${file.saved_reference_id}` : file.id,
            size: file.size || 0,
          },
          ...prev.savedReferences,
        ],
      }
    })
  }, [])

  useEffect(() => {
    refreshTasks()
  }, [refreshTasks])

  const hasPendingResults = useEffectEvent(() =>
    state.recentTasks.some(task => task.status === 'pending') || getPendingVideoTaskIds().length > 0
  )

  useEffect(() => {
    if (state.mode !== 'live') return
    const controller = new AbortController()
    let syncing = false
    let lastSyncStarted = performance.now()

    const syncResults = async (intervalTick = false) => {
      if (syncing || document.visibilityState !== 'visible' || !getInitData()) return
      const now = performance.now()
      if (intervalTick && now - lastSyncStarted < 30_000 && !hasPendingResults()) return
      lastSyncStarted = now
      syncing = true
      try {
        const accessRevision = chatAccessRevision.current
        const data = await bootstrapApp(controller.signal)
        if (!controller.signal.aborted) applyBootstrap(data, accessRevision)
      } catch (error) {
        if (!controller.signal.aborted && error instanceof MiniAppApiError && error.code === 'telegram_session_expired') {
          applyLockedState(error.message)
        }
      } finally {
        syncing = false
      }
    }

    const onVisible = () => {
      if (document.visibilityState === 'visible') void syncResults()
    }
    window.addEventListener('focus', onVisible)
    document.addEventListener('visibilitychange', onVisible)
    const timer = window.setInterval(() => void syncResults(true), 5_000)
    return () => {
      controller.abort()
      window.removeEventListener('focus', onVisible)
      document.removeEventListener('visibilitychange', onVisible)
      window.clearInterval(timer)
    }
  }, [applyBootstrap, applyLockedState, state.mode])

  useEffect(() => {
    if (pollRef.current) {
      window.clearInterval(pollRef.current)
      pollRef.current = null
    }
    if (!isTaskDetailOpen || !selectedTask || selectedTask.status !== 'pending') {
      return
    }
    if (!getInitData()) {
      return
    }
    pollRef.current = window.setInterval(async () => {
      try {
        const detail = await fetchTaskDetail(selectedTask.task_id)
        applyTaskDetail(detail)
        updateTask(selectedTask.task_id, {
          status: detail.status,
          result_url: detail.result_url || null,
          duration: detail.duration ?? undefined,
        })
        if (detail.status !== 'pending' && pollRef.current) {
          window.clearInterval(pollRef.current)
          pollRef.current = null
        }
      } catch {
        // Keep current task state; next manual refresh can recover.
      }
    }, 5000)

    return () => {
      if (pollRef.current) {
        window.clearInterval(pollRef.current)
        pollRef.current = null
      }
    }
  }, [applyTaskDetail, isTaskDetailOpen, selectedTask, updateTask])

  return (
    <AppContext.Provider
      value={{
        state,
        selectedTask,
        taskDetail,
        isTaskDetailOpen,
        isBalanceOpen,
        balanceRequest,
        activeWorkspace,
        feedDeepLink,
        promptPreset,
        videoPromptPreset,
        trendToRun,
        viewedProfileCode,
        activeTab,
        setActiveTab,
        openProfile,
        selectTask,
        closeTaskDetail,
        openBalance,
        closeBalance,
        openWorkspace,
        closeWorkspace,
        consumeFeedDeepLink,
        refreshTasks,
        refreshBalance,
        refreshTelegramChatAccess,
        setCredits,
        addTask,
        updateTask,
        setTaskDetail: applyTaskDetail,
        addSavedReference,
        setPromptPreset,
        setVideoPromptPreset,
        setTrendToRun,
      }}
    >
      {children}
      <WebPaymentHandoff />
    </AppContext.Provider>
  )
}

export function useApp() {
  const context = useContext(AppContext)
  if (!context) {
    throw new Error('useApp must be used within AppProvider')
  }
  return context
}

// Standalone generator forms are also rendered by isolated Jest/preview mounts.
// Optional access avoids binding their static cost rendering to the global app shell.
export function useOptionalApp() {
  return useContext(AppContext)
}
