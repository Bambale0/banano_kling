'use client'

import { isHiddenImageModel } from '@/lib/hidden-image-models'

import { ChristmasBow } from '../christmas-theme'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useApp } from '@/lib/app-context'
import { copyTextToClipboard } from '@/lib/clipboard'
import type { PromptItem, TrendGenerationSettings, TrendUserField } from '@/lib/types'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { deactivatePrompt, fetchPromptLink, fetchPrompts, sendMiniAppClientLog, submitPrompt, uploadFile } from '@/lib/api'
import { MediaUploadError } from '@/lib/media-upload-error'
import { publishSeedanceTrendUpload } from '@/lib/seedance-trend-admin-api'
import { SeedanceTrendUploadReferences, emptySeedanceUploadReferences, type SeedanceUploadReference } from '@/components/seedance-trend-upload-references'
import { isHappyWanModel } from '@/components/forms/happywan-form'
import { Wan3TrendDraftEditor, type Wan3TrendDraft } from '@/components/wan3-trend-draft-editor'
import { TREND_PREVIEW_MAX_BYTES, uploadTrendPreviewVideo, wan3SafeError } from '@/lib/wan3-prime-api'
import { updateTrendPreview } from '@/lib/trend-admin-api'
import { mediaAspectRatio, normalizeMiniAppMediaUrl, videoPreviewFrameUrl } from '@/lib/media-url'
import { formatTrendRepeatPrice } from '@/lib/trend-price'
import { isNavigableShareLink, platformForwardLink, tryOpenTelegramShareLink } from '@/lib/share-link-navigation'
import { currentAccountPlatform } from '@/lib/account-platform'
import { genjutsuCall, openGenjutsu, type Recipe } from '@/lib/genjutsu-api'
import { TrendRunnerDialog } from '@/components/trend-runner-dialog'
import { trendCardDescription } from '@/lib/trend-card-description'
import { TrendContentEditor } from '@/components/trend-content-editor'
import { TrendShowcase } from '@/components/trend-showcase'
import { DeferredVideoPreview } from '@/components/deferred-video-preview'
import { TrendPhotoChoiceEditor, trendPhotoChoicesValid } from '@/components/trend-photo-choice-editor'
import { TrendCategoryManager } from '@/components/trend-category-manager'
import { adminShowcaseAction, fetchTrendCatalog, resolveGenjutsuCatalogPrices, ShowcaseApiError, type ShowcaseCategory } from '@/lib/trend-catalog-api'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import {
  Film,
  Flame,
  Check,
  Copy,
  ImagePlus,
  Loader2,
  Plus,
  Repeat2,
  Sparkles,
  Trash2,
  Upload,
  Pencil,
  X,
} from 'lucide-react'

type TrendKind = 'image' | 'video'
type TrendPreviewKind = 'image' | 'video'

const TREND_TAG = 'trend'
const VIDEO_TREND_TAG = 'trend-video'
const VIDEO_PREVIEW_EXTENSIONS = new Set(['mp4', 'mov', 'm4v', 'webm'])
const IMAGE_PREVIEW_EXTENSIONS = new Set(['jpg', 'jpeg', 'png', 'webp', 'heic', 'heif', 'avif'])

const TEMPLATE_FIELD_PRESETS = ['Возраст', 'Имя', 'Надпись', 'Дата', 'Число'] as const
const NUMBER_FIELD_HINTS = ['возраст', 'число', 'цифр', 'количество', 'номер', 'рост', 'вес', 'лет', 'год', 'свеч']
const DATE_FIELD_HINTS = ['дата', 'date', 'день рождения', 'birthday']

function inferTemplateFieldType(field: string): TrendUserField['type'] {
  const normalized = field.trim().toLowerCase()
  if (DATE_FIELD_HINTS.some((hint) => normalized.includes(hint))) return 'date'
  return NUMBER_FIELD_HINTS.some((hint) => normalized.includes(hint)) ? 'number' : 'text'
}

function normalizedAdminField(label: string): TrendUserField {
  const clean = label.replace(/[{}]/g, '').trim().slice(0, 48)
  return {
    key: clean,
    label: clean,
    type: inferTemplateFieldType(clean),
    required: true,
    max_length: 160,
  }
}

function normalizedTags(trend: PromptItem) {
  return new Set((trend.tags || []).map((tag) => String(tag).trim().toLowerCase()))
}

function hasTrendTag(trend: PromptItem) {
  return normalizedTags(trend).has(TREND_TAG)
}

function hasVideoTag(trend: PromptItem) {
  return normalizedTags(trend).has(VIDEO_TREND_TAG)
}

const PINTEREST_TAGS = new Set(['pinterest', 'pinterest-repeat', 'repeat-pinterest'])

// Pinterest AI is intentionally excluded from the Trends showcase: it is
// reachable only via Services -> Pinterest AI, which launches the regular
// TrendRunnerDialog flow. Mirrors TrendRunnerDialog's isPinterestRepeatItem
// detection.
function isPinterestRepeatTrend(trend: PromptItem) {
  const tags = normalizedTags(trend)
  for (const tag of PINTEREST_TAGS) {
    if (tags.has(tag)) return true
  }
  return String(trend.title || '').toLowerCase().includes('pinterest')
}

function previewKindFromFile(file: File): TrendPreviewKind | null {
  const extension = file.name.split('.').pop()?.toLowerCase() || ''
  if (file.type.startsWith('video/') || VIDEO_PREVIEW_EXTENSIONS.has(extension)) return 'video'
  if (file.type.startsWith('image/') || IMAGE_PREVIEW_EXTENSIONS.has(extension)) return 'image'
  return null
}

function previewKindForTrend(trend: PromptItem, legacyVideoFallback = false): TrendPreviewKind {
  const explicit = String(trend.generation_settings?.preview_type || '').trim().toLowerCase()
  if (explicit === 'video' || explicit === 'image') return explicit

  const previewUrl = String(trend.preview_url || '').split('?', 1)[0].split('#', 1)[0]
  const extension = previewUrl.split('.').pop()?.toLowerCase() || ''
  if (VIDEO_PREVIEW_EXTENSIONS.has(extension)) return 'video'
  if (IMAGE_PREVIEW_EXTENSIONS.has(extension)) return 'image'
  return legacyVideoFallback ? 'video' : 'image'
}

function referenceIndices(items: SeedanceUploadReference[], mode: 'fixed' | 'replaceable', identityIndex?: number | null) {
  return items.flatMap((item, offset) => item.mode === mode && offset + 1 !== identityIndex ? [offset + 1] : [])
}

export function TrendsTab() {
  const { state, trendToRun, setTrendToRun } = useApp()
  const submittingRef = useRef(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const editFileInputRef = useRef<HTMLInputElement>(null)
  const previewUploadAttemptRef = useRef(0)
  const previewUploadPromiseRef = useRef<Promise<string | null> | null>(null)
  const editUploadAttemptRef = useRef(0)
  const editUploadPromiseRef = useRef<Promise<string | null> | null>(null)
  const [items, setItems] = useState<PromptItem[]>([])
  const [catalog, setCatalog] = useState<ShowcaseCategory[] | null>(null)
  const [catalogLoading, setCatalogLoading] = useState(true)
  const [catalogError, setCatalogError] = useState<string | null>(null)
  const catalogRequestRef = useRef(0)
  const [categoryManagerOpen, setCategoryManagerOpen] = useState(false)
  const [newTrendCategories, setNewTrendCategories] = useState<number[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [isCreateOpen, setIsCreateOpen] = useState(false)
  const [trendKind, setTrendKind] = useState<TrendKind>('image')
  const [previewKind, setPreviewKind] = useState<TrendPreviewKind>('image')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [promptText, setPromptText] = useState('')
  const [userFields, setUserFields] = useState<TrendUserField[]>([])
  const [customFieldName, setCustomFieldName] = useState('')
  const [model, setModel] = useState('banana_pro')
  const [genjutsuRecipes, setGenjutsuRecipes] = useState<Recipe[]>([])
  const [genjutsuRecipeId, setGenjutsuRecipeId] = useState('')
  const [videoDuration, setVideoDuration] = useState(5)
  const [trendRatio, setTrendRatio] = useState('1:1')
  const [imageQuality, setImageQuality] = useState('2K')
  const [previewUrl, setPreviewUrl] = useState('')
  const [uploadingPreview, setUploadingPreview] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [ownReferences, setOwnReferences] = useState(emptySeedanceUploadReferences)
  const [uploadingOwnReferences, setUploadingOwnReferences] = useState(false)
  const [removingId, setRemovingId] = useState<number | null>(null)
  const [copiedId, setCopiedId] = useState<number | null>(null)
  const [sharingTrend, setSharingTrend] = useState<{ id: number; title: string } | null>(null)
  const [shareLink, setShareLink] = useState('')
  const [shareLoading, setShareLoading] = useState(false)
  const [shareError, setShareError] = useState<string | null>(null)
  const [shareCopyStatus, setShareCopyStatus] = useState<'ready' | 'copying' | 'copied' | 'manual'>('ready')
  const shareInputRef = useRef<HTMLInputElement | null>(null)
  const shareRequestRef = useRef(0)
  useEffect(() => () => { shareRequestRef.current += 1 }, [])
  const [contentRefreshVersion, setContentRefreshVersion] = useState(0)
  const [editingTrend, setEditingTrend] = useState<PromptItem | null>(null)
  const [editPreviewUrl, setEditPreviewUrl] = useState('')
  const [uploadingEditPreview, setUploadingEditPreview] = useState(false)
  const [previewProgress, setPreviewProgress] = useState<number | null>(null)
  const [editPreviewProgress, setEditPreviewProgress] = useState<number | null>(null)
  const [retryPreviewFile, setRetryPreviewFile] = useState<File | null>(null)
  const [retryEditPreviewFile, setRetryEditPreviewFile] = useState<File | null>(null)
  const createUploadAbort = useRef<AbortController | null>(null)
  const editUploadAbort = useRef<AbortController | null>(null)

  useEffect(() => () => {
    previewUploadAttemptRef.current += 1
    editUploadAttemptRef.current += 1
    createUploadAbort.current?.abort()
    editUploadAbort.current?.abort()
  }, [])
  const [savingEdit, setSavingEdit] = useState(false)
  const [previewTrend, setPreviewTrend] = useState<PromptItem | null>(null)
  const [videoAspectRatios, setVideoAspectRatios] = useState<Record<number, string>>({})
  const [videoPreviewReady, setVideoPreviewReady] = useState<Record<number, boolean>>({})
  const [videoPreviewFailed, setVideoPreviewFailed] = useState<Record<number, boolean>>({})

  const [seedanceChoices, setSeedanceChoices] = useState<TrendUserField[]>([])
  const [seedanceChoiceBusy, setSeedanceChoiceBusy] = useState<Set<string>>(new Set())
  const [wanPhotoFields, setWanPhotoFields] = useState<TrendUserField[]>([])
  const [busyWanPhotoFields, setBusyWanPhotoFields] = useState<Set<string>>(new Set())
  const [genericPhotoFields, setGenericPhotoFields] = useState<TrendUserField[]>([])
  const [genericPhotoReferenceCount, setGenericPhotoReferenceCount] = useState(1)
  const [busyGenericPhotoFields, setBusyGenericPhotoFields] = useState<Set<string>>(new Set())
  const [wanDraft, setWanDraft] = useState<Wan3TrendDraft | null>(null)
  const curatedVideoModel = model === 'wan_3' || model === 'wan_3_prime' || isHappyWanModel(model) ? model : null
  const isWanUpload = trendKind === 'video' && curatedVideoModel !== null
  const wanMetadataIssue = isWanUpload
    ? Array.from(title.trim()).length > 60 ? 'Название тренда Wan — максимум 60 символов.'
      : Array.from(description.trim()).length > 200 ? 'Описание тренда Wan — максимум 200 символов.' : null
    : null
  const captureWanDraft = useCallback((draft: Wan3TrendDraft) => setWanDraft(draft), [])
  const validWanDraft = isWanUpload && wanDraft?.recipe.model === model ? wanDraft : null
  const wanScalarFieldsAvailable = isWanUpload
  const wanPhotoOptionsAvailable = isWanUpload
    && (validWanDraft?.recipe.scenario === 'reference' || validWanDraft?.recipe.scenario === 'edit')
  const scalarFieldLimit = Math.max(0, 6 - (wanPhotoOptionsAvailable ? wanPhotoFields.length : genericPhotoFields.length))
  useEffect(() => {
    if (!wanPhotoOptionsAvailable) {
      setWanPhotoFields(old => old.length ? [] : old)
      setBusyWanPhotoFields(old => old.size ? new Set() : old)
    }
  }, [wanPhotoOptionsAvailable])
  const wanPhotoSlots = wanPhotoOptionsAvailable
    ? (validWanDraft?.recipe.reference_image_urls || []).flatMap((_, index) =>
      validWanDraft?.replacementKeys.includes(`image:${index}`) ? [index] : [])
    : []
  const wanPhotoFieldsInvalid = wanPhotoOptionsAvailable && !trendPhotoChoicesValid(wanPhotoFields, wanPhotoSlots)
  const wanGenerationSettings = useMemo<TrendGenerationSettings | null>(() => validWanDraft ? {
    kind: 'video', model, preview_type: previewKind,
    wan3_recipe: { ...validWanDraft.recipe, prompt: validWanDraft.recipe.prompt.trim() },
    wan3_replacement_keys: validWanDraft.replacementKeys,
    ...(Object.keys(validWanDraft.referenceLabels).length ? { wan3_reference_labels: validWanDraft.referenceLabels } : {}),
    ...(wanPhotoOptionsAvailable && wanPhotoFields.length ? { happywan_repeat_fields: wanPhotoFields } : {}),
    ...(wanScalarFieldsAvailable && userFields.length ? { user_fields: userFields } : {}),
  } : null, [validWanDraft, model, previewKind, wanPhotoOptionsAvailable, wanPhotoFields, wanScalarFieldsAvailable, userFields])
  const wanSettingsIssue = useMemo(() => wanGenerationSettings && new Blob([JSON.stringify(wanGenerationSettings)]).size > 64_000
    ? 'Рецепт Wan превышает 64 000 байт. Сократите инструкцию или число материалов; текст не обрезается.' : null, [wanGenerationSettings])
  const wanPublicationIssue = wanMetadataIssue || wanSettingsIssue
  const isSeedanceUpload = trendKind === 'video' && (model === 'seedance_2' || model === 'seedance_2_5')
  const seedanceChoiceSlots = referenceIndices(ownReferences.images, 'replaceable', ownReferences.identityImageIndex)
  const hasOwnReferences = isSeedanceUpload && (ownReferences.images.length + ownReferences.videos.length + ownReferences.audios.length > 0)

  const isLive = state.mode === 'live'
  const isAdmin = state.user.isAdmin

  const refreshCatalog = useCallback(async (forceRefresh = false) => {
    const request = ++catalogRequestRef.current
    setCatalogError(null)
    if (!isLive) {
      setCatalog([])
      setCatalogLoading(false)
      return
    }
    setCatalogLoading(true)
    try {
      const loaded = await fetchTrendCatalog(6, forceRefresh)
      if (request !== catalogRequestRef.current) return
      setCatalog(loaded)
      // Catalog cards are usable immediately. Private Genjutsu recipe costs
      // are resolved by the existing actor-specific quote API in the background.
      void resolveGenjutsuCatalogPrices(loaded).then((priced) => {
        if (request === catalogRequestRef.current) setCatalog(priced)
      })
    } catch (e) {
      if (request !== catalogRequestRef.current) return
      if (e instanceof ShowcaseApiError
        && (e.status === 404 || e.code === 'invalid_catalog')) {
        // Only servers that do not implement the current catalog contract
        // may fall back to the older, heavier prompt-list endpoint.
        setCatalog(null)
      } else {
        // Timeout, auth and network failures must stop the spinner.
        // Keep previous cards, if any, and expose an explicit retry.
        setCatalog((current) => current ?? [])
        setCatalogError(e instanceof Error ? e.message : 'Не удалось загрузить тренды.')
      }
    } finally {
      if (request === catalogRequestRef.current) setCatalogLoading(false)
    }
  }, [isLive])

  const availableModels = trendKind === 'video'
    ? state.videoModels.filter((item) => item.supports.includes('imgtxt'))
    : state.imageModels
  const selectedTrendImageModel = state.imageModels.find((item) => item.id === model)
  const selectedTrendVideoModel = state.videoModels.find((item) => item.id === model)
  const genericPhotoMax = !isWanUpload && !isSeedanceUpload && model !== 'genjutsu'
    ? Math.min(12, trendKind === 'image' ? selectedTrendImageModel?.max_references || 0
      : selectedTrendVideoModel?.supports.includes('imgtxt') ? Math.max(1, (selectedTrendVideoModel.max_image_references || 0) + 1) : 0)
    : 0
  const genericPhotoSlots = Array.from({ length: Math.min(genericPhotoReferenceCount, genericPhotoMax) }, (_, index) => index)
  const resetGenericPhotoChoices = useCallback(() => {
    setGenericPhotoFields([])
    setGenericPhotoReferenceCount(1)
    setBusyGenericPhotoFields(new Set())
  }, [])
  const selectedGenjutsuRecipe = genjutsuRecipes.find((item) => item.id === genjutsuRecipeId)
  const trendImageQualities = useMemo(
    () => (
      selectedTrendImageModel?.id === 'banana_pro' || selectedTrendImageModel?.id === 'banana_2' || selectedTrendImageModel?.id === 'banana_2_classic' || selectedTrendImageModel?.id === 'banana_3'
        ? ['1K', '2K', '4K']
        : selectedTrendImageModel?.qualities?.length
          ? selectedTrendImageModel.qualities
          : ['basic']
    ),
    [selectedTrendImageModel],
  )

  const videoModelIds = useMemo(
    () => new Set(state.videoModels.map((item) => item.id)),
    [state.videoModels],
  )

  const isVideoTrend = useCallback(
    (trend: PromptItem) =>
      trend.category === 'video' ||
      hasVideoTag(trend) ||
      videoModelIds.has(String(trend.model || '')),
    [videoModelIds],
  )

  const photoTrends = useMemo(() => items.filter((item) => !isVideoTrend(item)), [isVideoTrend, items])
  const videoTrends = useMemo(() => items.filter((item) => isVideoTrend(item)), [isVideoTrend, items])

  const loadTrends = useCallback(async () => {
    if (!isLive) {
      setItems([])
      return
    }
    setLoading(true)
    setError(null)
    try {
      const trends = await fetchPrompts({ source: 'tag', tag: TREND_TAG, limit: 80 })
      let visible = trends.filter((trend) => hasTrendTag(trend) && !isPinterestRepeatTrend(trend))
      const recipeIds = Array.from(new Set(visible.map((trend) => trend.generation_settings?.genjutsu_recipe_id).filter((value): value is string => Boolean(value))))
      if (recipeIds.length) {
        try {
          const { costs } = await genjutsuCall<{ costs: Record<string, number | null> }>('recipe_costs', { recipe_ids: recipeIds })
          visible = visible.map((trend) => {
            const recipeId = trend.generation_settings?.genjutsu_recipe_id
            return recipeId && Object.prototype.hasOwnProperty.call(costs, recipeId)
              ? { ...trend, repeat_cost: costs[recipeId] }
              : trend
          })
        } catch { /* Trend catalog remains usable if Genjutsu pricing is temporarily unavailable. */ }
      }
      setItems(visible)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось загрузить тренды')
    } finally {
      setLoading(false)
    }
  }, [isLive])

  useEffect(() => {
    void refreshCatalog()
  }, [refreshCatalog])

  useEffect(() => {
    // Large legacy result lists can convert historical videos via FFmpeg.
    // Fetch them only when the smaller cached catalog endpoint is unavailable.
    if (!catalogLoading && catalog === null) void loadTrends()
  }, [catalog, catalogLoading, loadTrends])

  useEffect(() => {
    if (!isAdmin) return
    let active = true
    void genjutsuCall<{ items: Recipe[] }>('recipe_list').then((value) => {
      if (!active) return
      const items = Array.isArray(value.items) ? value.items : []
      setGenjutsuRecipes(items)
      setGenjutsuRecipeId((current) => current || items[0]?.id || '')
    }).catch(() => {
      if (active) setGenjutsuRecipes([])
    })
    return () => { active = false }
  }, [isAdmin])

  useEffect(() => {
    const models = trendKind === 'video' ? state.videoModels : state.imageModels
    const genjutsuSelected = trendKind === 'video' && model === 'genjutsu'
    if (!genjutsuSelected && !models.some((item) => item.id === model)) {
      setModel(models[0]?.id || (trendKind === 'video' ? 'v3_pro' : 'banana_pro'))
    }
  }, [model, state.imageModels, state.videoModels, trendKind])

  useEffect(() => {
    if (trendKind !== 'video' || !selectedTrendVideoModel) return
    const durations = hasOwnReferences ? selectedTrendVideoModel.durations.filter((duration) => duration > 0) : selectedTrendVideoModel.durations
    setVideoDuration((current) => (durations.includes(current) ? current : durations[0] || 5))
  }, [hasOwnReferences, selectedTrendVideoModel, trendKind])

  useEffect(() => {
    const selectedModel = trendKind === 'video'
      ? state.videoModels.find((item) => item.id === model)
      : state.imageModels.find((item) => item.id === model)
    const ratios = selectedModel?.ratios || []
    if (ratios.length && !ratios.includes(trendRatio)) {
      setTrendRatio(ratios[0])
    }
    if (trendKind === 'image' && !trendImageQualities.includes(imageQuality)) {
      setImageQuality(trendImageQualities[0] || 'basic')
    }
  }, [
    imageQuality,
    model,
    state.imageModels,
    state.videoModels,
    trendImageQualities,
    trendKind,
    trendRatio,
  ])

  useEffect(() => {
    setOwnReferences(emptySeedanceUploadReferences())
    setUploadingOwnReferences(false)
    resetGenericPhotoChoices()
    setUserFields([])
    setWanDraft(null)
    setWanPhotoFields([])
    setSeedanceChoices([])
    setSeedanceChoiceBusy(new Set())
    setBusyWanPhotoFields(new Set())
  }, [model, trendKind, resetGenericPhotoChoices])

  const clearPreview = () => {
    previewUploadAttemptRef.current += 1
    createUploadAbort.current?.abort()
    previewUploadPromiseRef.current = null
    setRetryPreviewFile(null)
    setPreviewProgress(null)
    setUploadingPreview(false)
    setPreviewUrl((current) => {
      if (current.startsWith('blob:')) URL.revokeObjectURL(current)
      return ''
    })
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const changeTrendKind = (nextKind: TrendKind) => {
    if (submittingRef.current || nextKind === trendKind) return
    setTrendKind(nextKind)
  }

  const changePreviewKind = (nextKind: TrendPreviewKind) => {
    if (submittingRef.current || nextKind === previewKind) return
    setPreviewKind(nextKind)
    clearPreview()
  }

  const resetForm = () => {
    clearPreview()
    setOwnReferences(emptySeedanceUploadReferences())
    setUploadingOwnReferences(false)
    setWanDraft(null)
    setTrendKind('image')
    setPreviewKind('image')
    setTitle('')
    setDescription('')
    setPromptText('')
    resetGenericPhotoChoices()
    setUserFields([])
    setCustomFieldName('')
    setModel(state.imageModels[0]?.id || 'banana_pro')
    setVideoDuration(5)
    setTrendRatio('1:1')
    setImageQuality('2K')
    setPreviewUrl('')
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const openEditTrend = (trend: PromptItem) => {
    if (isHiddenImageModel(trend.generation_settings?.model || trend.model)) return
    editUploadAttemptRef.current += 1
    editUploadAbort.current?.abort()
    setRetryEditPreviewFile(null)
    setEditPreviewProgress(null)
    setEditingTrend(trend)
    setEditPreviewUrl('')
    setError(null)
    if (editFileInputRef.current) editFileInputRef.current.value = ''
  }

  const applyTrend = (trend: PromptItem) => {
    if (isHiddenImageModel(trend.generation_settings?.model || trend.model)) return
    const recipeId = trend.generation_settings?.genjutsu_recipe_id
    if (recipeId) {
      openGenjutsu({ recipe_id: recipeId })
      return
    }
    setTrendToRun(trend)
  }

  const handlePreviewUpload = async (file?: File) => {
    if (!file || submittingRef.current) return
    const detectedKind = previewKindFromFile(file)
    if (!detectedKind || detectedKind !== previewKind) {
      setError(previewKind === 'video' ? 'Выберите видео MP4/WebM/MOV' : 'Выберите изображение JPG/PNG/WebP')
      return
    }
    if (detectedKind === 'video' && file.size > TREND_PREVIEW_MAX_BYTES) {
      setError('Промо-видео слишком большое, максимум 200MB')
      return
    }

    const attemptId = ++previewUploadAttemptRef.current
    const localPreviewUrl = URL.createObjectURL(file)
    createUploadAbort.current?.abort()
    const controller = new AbortController()
    createUploadAbort.current = controller
    setRetryPreviewFile(null)
    setPreviewProgress(detectedKind === 'video' ? 0 : null)
    setUploadingPreview(true)
    setError(null)
    setPreviewUrl((current) => {
      if (current.startsWith('blob:')) URL.revokeObjectURL(current)
      return localPreviewUrl
    })
    const uploadPromise = (detectedKind === 'video'
      ? uploadTrendPreviewVideo(file, controller.signal, (sent, total) => {
        if (previewUploadAttemptRef.current === attemptId) setPreviewProgress(Math.floor(sent / total * 100))
      })
      : uploadFile('image_reference', file))
      .then((uploaded) => uploaded.url)
      .catch((failure) => {
        if (previewUploadAttemptRef.current === attemptId) {
          setPreviewUrl((current) => current === localPreviewUrl ? '' : current)
          if (detectedKind === 'video') setRetryPreviewFile(file)
          setError(failure instanceof MediaUploadError ? failure.message : 'Не удалось загрузить превью. Повторите загрузку файла.')
        }
        return null
      })
    previewUploadPromiseRef.current = uploadPromise
    try {
      const uploadedUrl = await uploadPromise
      if (previewUploadAttemptRef.current !== attemptId) return
      if (uploadedUrl) setPreviewUrl(uploadedUrl)
    } finally {
      if (previewUploadAttemptRef.current === attemptId) {
        setUploadingPreview(false)
        previewUploadPromiseRef.current = null
      }
      URL.revokeObjectURL(localPreviewUrl)
    }
  }

  const handleEditPreviewUpload = async (file?: File) => {
    if (!file || !editingTrend) return
    const trend = editingTrend
    const detectedKind = previewKindFromFile(file)
    if (!detectedKind) {
      setError('Выберите изображение JPG/PNG/WebP или видео MP4/WebM/MOV')
      return
    }
    if (detectedKind === 'video' && file.size > TREND_PREVIEW_MAX_BYTES) {
      setError('Промо-видео слишком большое, максимум 200MB')
      return
    }

    const attemptId = ++editUploadAttemptRef.current
    const localPreviewUrl = URL.createObjectURL(file)
    editUploadAbort.current?.abort()
    const controller = new AbortController()
    editUploadAbort.current = controller
    setRetryEditPreviewFile(null)
    setEditPreviewProgress(detectedKind === 'video' ? 0 : null)
    setUploadingEditPreview(true)
    setError(null)
    setEditPreviewUrl((current) => {
      if (current.startsWith('blob:')) URL.revokeObjectURL(current)
      return localPreviewUrl
    })
    const uploadPromise = (detectedKind === 'video'
      ? uploadTrendPreviewVideo(file, controller.signal, (sent, total) => {
        if (editUploadAttemptRef.current === attemptId) setEditPreviewProgress(Math.floor(sent / total * 100))
      })
      : uploadFile('image_reference', file))
      .then(async (uploaded) => {
        if (editUploadAttemptRef.current !== attemptId || controller.signal.aborted) return null
        const updated = await updateTrendPreview(trend.id, uploaded.url, detectedKind)
        return { uploadedUrl: uploaded.url, updated }
      })
      .catch((e) => {
        if (editUploadAttemptRef.current === attemptId) {
          setEditPreviewUrl((current) => current === localPreviewUrl ? '' : current)
          if (detectedKind === 'video') setRetryEditPreviewFile(file)
          setError(e instanceof MediaUploadError ? e.message : 'Не удалось обновить превью.')
        }
        return null
      })
    editUploadPromiseRef.current = uploadPromise.then((result) => result?.uploadedUrl || null)
    try {
      const result = await uploadPromise
      if (editUploadAttemptRef.current !== attemptId) return
      if (result) {
        setEditPreviewUrl(result.uploadedUrl)
        setEditingTrend(result.updated)
        setItems((prev) => prev.map((item) => item.id === result.updated.id ? result.updated : item))
        await refreshCatalog(true)
      }
    } finally {
      if (editUploadAttemptRef.current === attemptId) {
        setUploadingEditPreview(false)
        editUploadPromiseRef.current = null
      }
      URL.revokeObjectURL(localPreviewUrl)
    }
  }

  const addUserField = (label: string) => {
    const field = normalizedAdminField(label)
    if (!field.key) return
    setUserFields((current) => {
      if (current.length >= scalarFieldLimit || current.some((item) => item.key.toLowerCase() === field.key.toLowerCase())) return current
      return [...current, field]
    })
    setCustomFieldName('')
  }

  const removeUserField = (key: string) => {
    setUserFields((current) => current.filter((field) => field.key !== key))
  }

  const handleCreate = async () => {
    if (!isAdmin || submittingRef.current || uploadingPreview || uploadingOwnReferences || validWanDraft?.busy || busyWanPhotoFields.size > 0 || seedanceChoiceBusy.size > 0 || busyGenericPhotoFields.size > 0) return
    if (isSeedanceUpload && !trendPhotoChoicesValid(seedanceChoices, seedanceChoiceSlots)) {
      setError('Проверьте заменяемые фото и заполните варианты одежды.')
      return
    }
    if (genericPhotoFields.length && (!genericPhotoMax || !trendPhotoChoicesValid(genericPhotoFields, genericPhotoSlots)
      || genericPhotoReferenceCount > genericPhotoMax || userFields.length + genericPhotoFields.length > 6)) {
      setError('Проверьте количество фото, заменяемые слоты и варианты изображений.')
      return
    }
    const isGenjutsu = trendKind === 'video' && model === 'genjutsu'
    if (isWanUpload && (wanPublicationIssue || !validWanDraft || validWanDraft.issue)) {
      setError(wanPublicationIssue || validWanDraft?.issue || 'Заполните рецепт Wan перед публикацией')
      return
    }
    if (wanPhotoFieldsInvalid) {
      setError('Укажите название, выберите разное заменяемое фото для каждой группы и добавьте варианты.')
      return
    }
    if (wanScalarFieldsAvailable && (
      userFields.length > scalarFieldLimit || userFields.some(field => !field.key.trim() || !field.original_value?.trim())
    )) {
      setError('Укажите исходное значение каждого поля. Всего можно добавить не больше 6 параметров, включая варианты фото.')
      return
    }
    const hiddenPrompt = isWanUpload ? validWanDraft!.recipe.prompt.trim() : promptText.trim()
    if (!title.trim() || !previewUrl || !model || (!isGenjutsu && !hiddenPrompt.trim())) {
      setError(isGenjutsu ? 'Заполните название, preview и выберите рецепт Genjutsu' : 'Заполните название, preview, нейросеть и скрытый prompt')
      return
    }
    if (isGenjutsu && !selectedGenjutsuRecipe) {
      setError('Сначала создайте и выберите приватный рецепт Genjutsu')
      return
    }
    if (!isGenjutsu && !isWanUpload && userFields.some((field) => !field.key.trim())) {
      setError('Укажите название поля шаблона')
      return
    }
    if (hasOwnReferences && !ownReferences.identityImageIndex) {
      setError('Для шаблона выберите фото для замены лица')
      return
    }
    submittingRef.current = true
    setSubmitting(true)
    setError(null)
    try {
      let finalPreviewUrl = previewUrl
      if (finalPreviewUrl.startsWith('blob:') && previewUploadPromiseRef.current) {
        setError('Дожидаюсь сохранения preview на сервере…')
        const uploadedUrl = await previewUploadPromiseRef.current
        if (!uploadedUrl) {
          setError('Не удалось сохранить preview. Повторите загрузку файла.')
          return
        }
        finalPreviewUrl = uploadedUrl
        setPreviewUrl(uploadedUrl)
      }
      if (finalPreviewUrl.startsWith('blob:')) {
        setError('Preview еще не сохранен на сервере. Подождите несколько секунд и повторите.')
        return
      }

      const generationSettings: TrendGenerationSettings = wanGenerationSettings
        ? wanGenerationSettings
        : isGenjutsu && selectedGenjutsuRecipe
        ? {
            kind: 'video',
            user_input: 'photo',
            model: 'genjutsu',
            ratio: '16:9',
            preview_type: previewKind,
            genjutsu_recipe_id: selectedGenjutsuRecipe.id,
            reference_count: selectedGenjutsuRecipe.slots.length,
            reference_labels: selectedGenjutsuRecipe.slots.map((slot) => slot.label),
            automatic_hidden_references: true,
            user_fields: selectedGenjutsuRecipe.user_fields,
          }
        : trendKind === 'video'
        ? {
            kind: 'video',
            user_input: 'photo',
            model,
            ratio: trendRatio,
            preview_type: previewKind,
            user_fields: userFields.length ? userFields : undefined,
            scenario: 'imgtxt',
            duration: videoDuration,
            grok_mode: selectedTrendVideoModel?.grok_modes?.[0] || 'normal',
            grok_resolution: selectedTrendVideoModel?.grok_resolutions?.[0] || '480p',
            veo_generation_type:
              selectedTrendVideoModel?.veo_generation_types?.find((value) =>
                value.toUpperCase().includes('IMAGE'),
              ) ||
              selectedTrendVideoModel?.veo_generation_types?.[0] ||
              'IMAGE_2_VIDEO',
            veo_translation: true,
            veo_resolution: selectedTrendVideoModel?.veo_resolutions?.[0] || '720p',
            veo_seed: null,
            veo_watermark: '',
            kling_negative_prompt: '',
            kling_cfg_scale: 0.5,
            omni_resolution: selectedTrendVideoModel?.omni_resolutions?.[0] || '720p',
            omni_seed: null,
            omni_audio_ids: [],
            omni_character_ids: [],
            omni_base_voice: selectedTrendVideoModel?.omni_base_voices?.[0] || 'achernar',
            omni_voice_name: '',
            omni_voice_description: '',
            omni_example_dialogue: '',
            omni_character_name: '',
            omni_character_audio_ids: [],
          }
        : {
            kind: 'image',
            user_input: 'photo',
            model,
            ratio: trendRatio,
            preview_type: previewKind,
            user_fields: userFields.length ? userFields : undefined,
            quality: imageQuality,
            count: 1,
            nsfw_checker: false,
            nsfw_enabled: false,
          }

      if (genericPhotoMax && genericPhotoFields.length) {
        generationSettings.generic_photo_reference_count = genericPhotoReferenceCount
        generationSettings.generic_photo_choice_fields = genericPhotoFields
      }
      const created = hasOwnReferences && isSeedanceUpload && ownReferences.identityImageIndex
        ? await publishSeedanceTrendUpload({
            model: model as 'seedance_2' | 'seedance_2_5',
            title: title.trim(),
            description: description.trim(),
            promptText: promptText.trim(),
            previewUrl: finalPreviewUrl,
            previewType: previewKind,
            imageUrls: ownReferences.images.map((item) => item.url),
            videoUrls: ownReferences.videos.map((item) => item.url),
            audioUrls: ownReferences.audios.map((item) => item.url),
            identityImageIndex: ownReferences.identityImageIndex,
            photoSlotLabels: Object.fromEntries(ownReferences.images.flatMap((item, index) =>
              (ownReferences.identityImageIndex === index + 1 || item.mode === 'replaceable') && item.caption?.trim()
                ? [[`image:${index + 1}`, item.caption.trim()]] : [])),
            fixedImageIndices: referenceIndices(ownReferences.images, 'fixed', ownReferences.identityImageIndex),
            fixedVideoIndices: referenceIndices(ownReferences.videos, 'fixed'),
            fixedAudioIndices: referenceIndices(ownReferences.audios, 'fixed'),
            replaceableImageIndices: referenceIndices(ownReferences.images, 'replaceable', ownReferences.identityImageIndex),
            replaceableVideoIndices: referenceIndices(ownReferences.videos, 'replaceable'),
            replaceableAudioIndices: referenceIndices(ownReferences.audios, 'replaceable'),
            duration: videoDuration,
            aspectRatio: trendRatio,
            userFields,
            ...(seedanceChoices.length ? { imageChoiceFields: seedanceChoices } : {}),
          })
        : await submitPrompt({
        title: title.trim(),
        description: description.trim(),
        promptText: isGenjutsu && selectedGenjutsuRecipe ? `Genjutsu recipe ${selectedGenjutsuRecipe.id}` : hiddenPrompt,
        previewUrl: finalPreviewUrl,
        model,
        tags: trendKind === 'video'
          ? [TREND_TAG, VIDEO_TREND_TAG]
          : [TREND_TAG],
        generationSettings,
      })
      // Publication and folder placement are separate transactions. A folder
      // failure must not entice an admin to publish the same paid template again.
      let categoriesSaved = true
      if (newTrendCategories.length) {
        try {
          await adminShowcaseAction({
            op: 'set_trend_categories',
            trend_id: created.id,
            category_ids: newTrendCategories,
          })
        } catch {
          categoriesSaved = false
        }
      }
      setItems((prev) => [created, ...prev.filter((item) => item.id !== created.id)])
      resetForm()
      setNewTrendCategories([])
      setIsCreateOpen(false)
      await refreshCatalog(true)
      if (!categoriesSaved) {
        setError('Тренд опубликован, но не удалось назначить папки. Откройте «Категории» и разместите его вручную. Повторно публиковать не нужно.')
      }
    } catch (e) {
      setError(isWanUpload ? wan3SafeError(e, 'Не удалось опубликовать тренд. Проверьте настройки и файлы, затем повторите.') : e instanceof Error ? e.message : 'Не удалось опубликовать тренд')
    } finally {
      submittingRef.current = false
      setSubmitting(false)
    }
  }

  const handleRemove = async (trend: PromptItem) => {
    if (!isAdmin || removingId !== null) return
    setRemovingId(trend.id)
    setError(null)
    try {
      await deactivatePrompt(trend.id)
      setItems((prev) => prev.filter((item) => item.id !== trend.id))
      await refreshCatalog(true)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось убрать тренд')
    } finally {
      setRemovingId(null)
    }
  }

  const handleSaveEdit = async () => {
    if (!isAdmin || !editingTrend || savingEdit) return
    setSavingEdit(true)
    try {
      setEditingTrend(null)
      setRetryEditPreviewFile(null)
      setEditPreviewUrl('')
      if (editFileInputRef.current) editFileInputRef.current.value = ''
    } finally {
      setSavingEdit(false)
    }
  }

  const markCopied = (trendId: number) => {
    setCopiedId(trendId)
    window.setTimeout(() => setCopiedId((current) => current === trendId ? null : current), 1800)
  }

  const reportDeniedClipboard = () => {
    // Never send the actual link or referral token to telemetry.
    sendMiniAppClientLog('trend-share-clipboard-denied', {
      message: `platform=${window.Telegram?.WebApp?.platform || 'unknown'}; native_share=${typeof navigator.share === 'function'}`,
    })
  }

  const loadShareLink = async (trend: { id: number; title: string }, request: number) => {
    setShareLink('')
    setShareLoading(true)
    setShareError(null)
    setShareCopyStatus('ready')
    try {
      // The authenticated referral URL is owned by the backend; never
      // reconstruct its query parameters from the catalog or client profile.
      const link = await fetchPromptLink(trend.id)
      if (request !== shareRequestRef.current) return
      if (!isNavigableShareLink(link)) throw new Error('Сервер вернул некорректную ссылку на тренд')
      setShareLink(link)

      const platform = window.Telegram?.WebApp?.platform
      const isIOS = platform === 'ios' || /iPhone|iPad|iPod/i.test(navigator.userAgent)
      if (isIOS) {
        // The POST above consumes the original iOS WKWebView tap activation.
        // Copy must be a separate, direct user gesture against a visible field.
        setShareCopyStatus('ready')
      } else {
        setShareCopyStatus('copying')
        try {
          await copyTextToClipboard(link)
          if (request === shareRequestRef.current) {
            setShareCopyStatus('copied')
            markCopied(trend.id)
          }
        } catch {
          if (request === shareRequestRef.current) {
            setShareCopyStatus('manual')
            reportDeniedClipboard()
          }
        }
      }
    } catch (e) {
      if (request === shareRequestRef.current) {
        setShareError(e instanceof Error ? e.message : 'Не удалось получить ссылку на тренд')
      }
    } finally {
      if (request === shareRequestRef.current) setShareLoading(false)
    }
  }

  const openShareLink = (trend: PromptItem) => {
    const request = ++shareRequestRef.current
    setError(null)
    setSharingTrend({ id: trend.id, title: trend.title })
    void loadShareLink(trend, request)
  }

  const copyShareLink = async () => {
    const link = shareLink
    const trendId = sharingTrend?.id
    if (!link || !trendId || shareLoading) return
    const request = shareRequestRef.current
    setShareCopyStatus('copying')
    try {
      // No network await before this call; iOS selection occurs inside the tap.
      await copyTextToClipboard(link, shareInputRef.current)
      if (request === shareRequestRef.current) {
        setShareCopyStatus('copied')
        markCopied(trendId)
      }
    } catch {
      if (request === shareRequestRef.current) {
        setShareCopyStatus('manual')
        reportDeniedClipboard()
      }
    }
  }

  const closeShareLink = () => {
    shareRequestRef.current += 1
    setSharingTrend(null)
    setShareLink('')
    setShareError(null)
    setShareCopyStatus('ready')
    setShareLoading(false)
  }

  const rememberVideoAspectRatio = (trendId: number, video: HTMLVideoElement) => {
    const width = Number(video.videoWidth || 0)
    const height = Number(video.videoHeight || 0)
    if (!width || !height) return
    setVideoAspectRatios((current) => {
      const ratio = `${width} / ${height}`
      return current[trendId] === ratio ? current : { ...current, [trendId]: ratio }
    })
  }

  const setVideoCardReady = (trendId: number, ready: boolean) => {
    setVideoPreviewReady((current) => (
      current[trendId] === ready ? current : { ...current, [trendId]: ready }
    ))
  }

  const setVideoCardFailed = (trendId: number, failed: boolean) => {
    setVideoPreviewFailed((current) => (
      current[trendId] === failed ? current : { ...current, [trendId]: failed }
    ))
  }

  const renderTrendGrid = (trendItems: PromptItem[], sectionTitle: string, videoSection: boolean) => {
    if (!trendItems.length) return null
    return (
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="font-serif text-lg font-semibold text-foreground">{sectionTitle}</h3>
          <span className="rounded-full bg-secondary/60 px-2.5 py-1 text-xs text-muted-foreground">{trendItems.length}</span>
        </div>
        <div className="grid grid-cols-2 items-start gap-3 md:grid-cols-3">
          {trendItems.map((trend) => {
            const modelLabel = videoSection
              ? state.videoModels.find((item) => item.id === trend.model)?.label
              : state.imageModels.find((item) => item.id === trend.model)?.label
            const mediaKind = previewKindForTrend(trend, videoSection)
            const posterUrl = trend.preview_poster_url
              ? normalizeMiniAppMediaUrl(trend.preview_poster_url)
              : ''
            const repeatPrice = formatTrendRepeatPrice(trend)
            return (
              <article key={trend.id} className="christmas-frost relative glass min-w-0 overflow-hidden rounded-2xl border border-border/50">
                <div className="relative bg-secondary/40">
                  {trend.preview_url ? mediaKind === 'video' ? (
                    <div className="relative w-full overflow-hidden bg-black">
                      <DeferredVideoPreview
                        src={videoPreviewFrameUrl(trend.preview_url)}
                        poster={posterUrl || undefined}
                        muted
                        autoPlay
                        loop
                        playsInline
                        onLoadedMetadata={(event) => rememberVideoAspectRatio(trend.id, event.currentTarget)}
                        onLoadedData={() => {
                          setVideoCardFailed(trend.id, false)
                          setVideoCardReady(trend.id, true)
                        }}
                        onCanPlay={() => {
                          setVideoCardFailed(trend.id, false)
                          setVideoCardReady(trend.id, true)
                        }}
                        onPlaying={() => {
                          setVideoCardFailed(trend.id, false)
                          setVideoCardReady(trend.id, true)
                        }}
                        onLoadStart={() => {
                          setVideoCardFailed(trend.id, false)
                          setVideoCardReady(trend.id, false)
                        }}
                        onWaiting={() => setVideoCardReady(trend.id, false)}
                        onError={() => {
                          setVideoCardFailed(trend.id, true)
                          setVideoCardReady(trend.id, false)
                        }}
                        style={{ aspectRatio: videoAspectRatios[trend.id] || mediaAspectRatio(trend.generation_settings?.ratio) }}
                        className="w-full bg-black object-contain"
                      />
                      <span className="pointer-events-none absolute bottom-2 left-2 rounded-full bg-black/65 px-2.5 py-1 text-[10px] font-medium text-white backdrop-blur">
                        Как это работает
                      </span>
                      {posterUrl && (!videoPreviewReady[trend.id] || videoPreviewFailed[trend.id]) ? (
                        <img
                          src={posterUrl}
                          alt=""
                          aria-hidden="true"
                          loading="lazy"
                          className="absolute inset-0 h-full w-full bg-secondary/40 object-contain"
                          style={{ aspectRatio: videoAspectRatios[trend.id] || mediaAspectRatio(trend.generation_settings?.ratio) }}
                        />
                      ) : null}
                      {!posterUrl && videoPreviewFailed[trend.id] ? (
                        <div
                          className="absolute inset-0 flex items-center justify-center bg-secondary/70 text-gold"
                          style={{ aspectRatio: videoAspectRatios[trend.id] || mediaAspectRatio(trend.generation_settings?.ratio) }}
                        >
                          <Sparkles className="h-8 w-8" />
                        </div>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => setPreviewTrend(trend)}
                        aria-label={`Открыть промо-видео ${trend.title} крупно`}
                        className="absolute right-2 top-2 grid h-9 w-9 place-items-center rounded-full bg-black/60 text-white backdrop-blur"
                      >
                        <Film className="h-4 w-4" />
                      </button>
                    </div>
                  ) : (
                    <img src={normalizeMiniAppMediaUrl(trend.preview_url)} alt={trend.title} loading="lazy" className="h-auto max-h-[420px] w-full object-contain" />
                  ) : (
                    <div className={videoSection ? 'flex aspect-video items-center justify-center' : 'flex aspect-square items-center justify-center'}><Sparkles className="h-8 w-8 text-gold" /></div>
                  )}
                </div>
                <div className="space-y-2.5 p-3">
                  <div><h4 className="line-clamp-2 text-sm font-semibold text-foreground">{trend.title}</h4>{trendCardDescription(trend) ? <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{trendCardDescription(trend)}</p> : null}</div>
                  {isAdmin && Number.isSafeInteger(trend.successful_runs_count) && (trend.successful_runs_count ?? -1) >= 0 ? <p className="text-xs" aria-label={'Успешных повторов: ' + trend.successful_runs_count}>✅ Успешных повторов: {trend.successful_runs_count}</p> : null}
                  <div className="truncate rounded-lg bg-secondary/55 px-2 py-1.5 text-[10px] text-muted-foreground">{modelLabel || trend.model}</div>
                  {!isHiddenImageModel(trend.generation_settings?.model || trend.model) && <Button type="button" size="sm" className="w-full bg-gold text-primary-foreground hover:bg-gold/90" onClick={() => applyTrend(trend)}><Repeat2 className="h-3.5 w-3.5" />{repeatPrice ? 'Повторить · ' + repeatPrice : 'Повторить'}</Button>}
                  <div className={isAdmin ? 'grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] gap-2' : 'grid'}>
                    <Button type="button" size="sm" variant="secondary" onClick={() => openShareLink(trend)}>{copiedId === trend.id ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}{copiedId === trend.id ? 'Скопировано' : 'Ссылка'}</Button>
                    {isAdmin && !isHiddenImageModel(trend.generation_settings?.model || trend.model) ? <Button type="button" variant="secondary" size="sm" className="min-w-0 px-2 text-xs" onClick={() => openEditTrend(trend)} aria-label="Редактировать тренд"><Pencil className="h-3.5 w-3.5" /><span className="truncate">Редактировать</span></Button> : null}
                    {isAdmin ? <Button type="button" variant="secondary" size="icon" onClick={() => void handleRemove(trend)} disabled={removingId === trend.id} aria-label="Убрать тренд">{removingId === trend.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}</Button> : null}
                  </div>
                </div>
              </article>
            )
          })}
        </div>
      </section>
    )
  }

  return (
    <div className="space-y-5 px-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Flame className="h-5 w-5 text-gold" />
            <h2 className="christmas-heading font-serif text-xl font-semibold text-foreground">Тренды</h2>
          </div>
          <p className="mt-1 max-w-xl text-sm text-muted-foreground">
            Готовые фото- и видео-шаблоны от команды NEUROMIX.
          </p>
        </div>
        {isAdmin ? (
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
          <Button type="button" size="sm" variant="secondary" className="christmas-control relative" onClick={() => setCategoryManagerOpen(true)}>
            Категории
          </Button>
          <Button
            type="button"
            size="sm"
            className="christmas-control relative shrink-0 bg-gold text-primary-foreground hover:bg-gold/90"
            disabled={submitting}
            onClick={() => {
              if (submittingRef.current) return
              if (isCreateOpen) {
                resetGenericPhotoChoices()
                setWanDraft(null)
                setOwnReferences(emptySeedanceUploadReferences())
                setSeedanceChoices([])
                setSeedanceChoiceBusy(new Set())
                setUploadingOwnReferences(false)
                if (uploadingPreview || retryPreviewFile) clearPreview()
                setError(null)
              }
              setIsCreateOpen((value) => !value)
            }}
          >
            <ChristmasBow className="christmas-button-bow" />
            {isCreateOpen ? <X className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
            {isCreateOpen ? 'Закрыть' : 'Добавить'}
          </Button>
          </div>
        ) : null}
      </div>

      {isAdmin && isCreateOpen ? (
        <section className="glass min-w-0 rounded-2xl border border-gold/25 p-4">
          <fieldset disabled={submitting} className="min-w-0 space-y-4">
          <div>
            <p className="text-sm font-semibold text-foreground">Новый тренд</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Пользователи увидят обложку или промо-видео и описание, но не увидят скрытый prompt.
            </p>
          </div>

          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => changeTrendKind('image')}
              className={`rounded-xl border px-3 py-3 text-sm font-medium transition ${
                trendKind === 'image'
                  ? 'border-gold/50 bg-gold/15 text-gold'
                  : 'border-border/50 bg-secondary/40 text-muted-foreground'
              }`}
            >
              Фото-тренд
            </button>
            <button
              type="button"
              onClick={() => changeTrendKind('video')}
              className={`rounded-xl border px-3 py-3 text-sm font-medium transition ${
                trendKind === 'video'
                  ? 'border-gold/50 bg-gold/15 text-gold'
                  : 'border-border/50 bg-secondary/40 text-muted-foreground'
              }`}
            >
              Видео-тренд
            </button>
          </div>

          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Название тренда"
            maxLength={isWanUpload ? 60 : 80}
            className="h-11 w-full rounded-xl border border-border/50 bg-secondary/50 px-3 text-sm outline-none focus:border-gold/50"
          />

          <Textarea
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder={
              trendKind === 'video'
                ? 'Что получится и какие исходники нужны'
                : 'Что получится и какое фото лучше загрузить'
            }
            className="min-h-[76px] resize-none bg-secondary/50"
            maxLength={isWanUpload ? 200 : 240}
          />
          {wanPublicationIssue ? <p role="alert" className="text-xs text-destructive">{wanPublicationIssue}</p> : null}

          <label className="block space-y-2">
            <span className="text-xs font-medium text-muted-foreground">
              {trendKind === 'video' ? 'Видео-нейросеть' : 'Нейросеть для фото'}
            </span>
            <select
              aria-label={trendKind === 'video' ? 'Видео-нейросеть' : 'Нейросеть для фото'}
              value={model}
              onChange={(event) => setModel(event.target.value)}
              className="h-11 w-full rounded-xl border border-border/50 bg-secondary/70 px-3 text-sm text-foreground outline-none focus:border-gold/50"
            >
              {trendKind === 'video' && <option value="genjutsu">Genjutsu</option>}
              {availableModels.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.id === 'wan_3' ? 'Wan 3.0 Video' : item.id === 'wan_3_prime' ? 'Wan 3.0 Video Prime' : item.label.replace('🔥 НОВИНКА', '').trim()}
                </option>
              ))}
            </select>
          </label>

          {trendKind === 'video' && model === 'genjutsu' ? (
            <div className="space-y-3 rounded-2xl border border-gold/30 bg-gold/5 p-3">
              <label className="block space-y-2">
                <span className="text-xs font-medium text-muted-foreground">Приватный рецепт Genjutsu</span>
                <select value={genjutsuRecipeId} onChange={(event) => setGenjutsuRecipeId(event.target.value)} className="h-11 w-full rounded-xl border border-border/50 bg-secondary/70 px-3 text-sm">
                  <option value="">Выберите рецепт</option>
                  {genjutsuRecipes.map((recipe) => <option key={recipe.id} value={recipe.id}>{recipe.title} · {recipe.slots.length} фото{recipe.current_cost !== null ? ` · ${recipe.current_cost}🍌` : ''}</option>)}
                </select>
              </label>
              {selectedGenjutsuRecipe ? <p className="text-xs text-muted-foreground">Шагов: {selectedGenjutsuRecipe.steps.length}. Поля и роли берутся из рецепта автоматически; скрытый prompt в карточку тренда не попадает.</p> : <p className="text-xs text-muted-foreground">Создайте рецепт в Genjutsu, затем выберите его здесь.</p>}
            </div>
          ) : isWanUpload ? (
            <>
              <Wan3TrendDraftEditor key={model} model={curatedVideoModel!} disabled={submitting} onChange={captureWanDraft} />
              {wanPhotoOptionsAvailable && <TrendPhotoChoiceEditor
                modelLabel={isHappyWanModel(model) ? 'HappyWan' : model === 'wan_3_prime' ? 'Wan 3.0 Prime' : 'Wan 3.0'} slotLabelOffset={1} privatePreview keyPrefix="photo_option_"
                slots={wanPhotoSlots} fields={wanPhotoFields} maxFields={Math.max(0, 6 - userFields.length)} disabled={submitting}
                onChange={setWanPhotoFields} onBusyChange={(key, busy) => setBusyWanPhotoFields(old => {
                  const next = new Set(old)
                  if (busy) next.add(key); else next.delete(key)
                  return next
                })} />}
            </>
          ) : trendKind === 'video' ? (
            <div className="grid grid-cols-2 gap-3">
              <label className="block space-y-2">
                <span className="text-xs font-medium text-muted-foreground">Формат</span>
                <select value={trendRatio} onChange={(event) => setTrendRatio(event.target.value)} className="h-11 w-full rounded-xl border border-border/50 bg-secondary/70 px-3 text-sm text-foreground">
                  {(selectedTrendVideoModel?.ratios || ['16:9']).map((ratio) => (
                    <option key={ratio} value={ratio}>{ratio}</option>
                  ))}
                </select>
              </label>
              <label className="block space-y-2">
                <span className="text-xs font-medium text-muted-foreground">Длительность</span>
                <select value={videoDuration} onChange={(event) => setVideoDuration(Number(event.target.value))} className="h-11 w-full rounded-xl border border-border/50 bg-secondary/70 px-3 text-sm text-foreground">
                  {(selectedTrendVideoModel?.durations || [5]).filter((duration) => !hasOwnReferences || duration > 0).map((duration) => (
                    <option key={duration} value={duration}>{duration} сек</option>
                  ))}
                </select>
              </label>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-3">
              <label className="block space-y-2">
                <span className="text-xs font-medium text-muted-foreground">Формат</span>
                <select value={trendRatio} onChange={(event) => setTrendRatio(event.target.value)} className="h-11 w-full rounded-xl border border-border/50 bg-secondary/70 px-3 text-sm text-foreground">
                  {(selectedTrendImageModel?.ratios || ['1:1']).map((ratio) => (
                    <option key={ratio} value={ratio}>{ratio}</option>
                  ))}
                </select>
              </label>
              <label className="block space-y-2">
                <span className="text-xs font-medium text-muted-foreground">Качество</span>
                <select value={imageQuality} onChange={(event) => setImageQuality(event.target.value)} className="h-11 w-full rounded-xl border border-border/50 bg-secondary/70 px-3 text-sm text-foreground">
                  {trendImageQualities.map((quality) => (
                    <option key={quality} value={quality}>{quality}</option>
                  ))}
                </select>
              </label>
            </div>
          )}

          <div className="space-y-3">
            <div>
              <span className="text-xs font-medium text-muted-foreground">Промо / превью карточки</span>
              <p className="mt-1 text-xs text-muted-foreground">Это отдельный медиа-пример. Фото-тренд может иметь видео-инструкцию «как пользоваться режимом».</p>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => changePreviewKind('image')}
                className={`rounded-xl border px-3 py-2.5 text-xs font-medium transition ${previewKind === 'image' ? 'border-gold/50 bg-gold/15 text-gold' : 'border-border/50 bg-secondary/40 text-muted-foreground'}`}
              >
                Фото-обложка
              </button>
              <button
                type="button"
                onClick={() => changePreviewKind('video')}
                className={`rounded-xl border px-3 py-2.5 text-xs font-medium transition ${previewKind === 'video' ? 'border-gold/50 bg-gold/15 text-gold' : 'border-border/50 bg-secondary/40 text-muted-foreground'}`}
              >
                Промо-видео
              </button>
            </div>

            {previewUrl ? (
              <div className="relative overflow-hidden rounded-2xl border border-border/50 bg-secondary/40">
                {previewKind === 'video' ? (
                  <video
                    src={previewUrl}
                    controls
                    data-audio-enabled="true"
                    loop
                    playsInline
                    preload="metadata"
                    className="h-auto max-h-[70vh] w-full bg-black object-contain"
                  />
                ) : (
                  <img
                    src={previewUrl}
                    alt="Preview тренда"
                    className="h-auto max-h-[70vh] w-full object-contain"
                  />
                )}
                <button
                  type="button"
                  onClick={clearPreview}
                  className="absolute right-2 top-2 rounded-full bg-background/80 p-2 text-foreground backdrop-blur"
                  aria-label="Удалить preview"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            ) : (
              <div className="relative flex aspect-[16/9] w-full flex-col items-center justify-center gap-2 overflow-hidden rounded-2xl border border-dashed border-border/70 bg-secondary/35 p-4 text-sm text-muted-foreground transition-colors hover:border-gold/40 hover:text-foreground">
                <input
                  ref={fileInputRef}
                  aria-label="Preview тренда"
                  type="file"
                  accept={previewKind === 'video' ? 'video/mp4,video/webm,video/quicktime' : 'image/jpeg,image/png,image/webp,image/avif'}
                  className="relative z-10 block w-full cursor-pointer rounded-lg border border-border/60 bg-background/80 px-3 py-2 text-sm text-foreground disabled:cursor-not-allowed disabled:opacity-60 file:mr-3 file:rounded-md file:border-0 file:bg-gold file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-primary-foreground"
                  disabled={uploadingPreview}
                  onChange={(event) => void handlePreviewUpload(event.target.files?.[0])}
                />
                {uploadingPreview ? (
                  <Loader2 className="h-6 w-6 animate-spin" />
                ) : previewKind === 'video' ? (
                  <Film className="h-7 w-7" />
                ) : (
                  <ImagePlus className="h-7 w-7" />
                )}
                {uploadingPreview ? 'Загружаю…' : previewKind === 'video' ? 'Загрузить промо-видео' : 'Загрузить обложку'}
              </div>
            )}
            {uploadingPreview ? (
              <p role="status" className="text-xs text-muted-foreground">
                {previewProgress === null || previewProgress === 100 ? 'Сохраняю превью…' : `Загружаю промо-видео: ${previewProgress}%`}
              </p>
            ) : retryPreviewFile ? (
              <Button type="button" variant="secondary" onClick={() => void handlePreviewUpload(retryPreviewFile)}>Повторить загрузку видео</Button>
            ) : null}
          </div>

          {isSeedanceUpload && <SeedanceTrendUploadReferences
            key={`${trendKind}:${model}`}
            value={ownReferences}
            model={selectedTrendVideoModel}
            onChange={next => {
              if (!next.images.length) {
                setSeedanceChoices([])
                setSeedanceChoiceBusy(new Set())
              }
              setOwnReferences(next)
            }}
            onUploadingChange={setUploadingOwnReferences}
            disabled={submitting}
          />}

          {isSeedanceUpload && <TrendPhotoChoiceEditor modelLabel="Seedance" keyPrefix="seedance_photo_" slots={seedanceChoiceSlots} fields={seedanceChoices}
            disabled={submitting || uploadingOwnReferences} onChange={setSeedanceChoices}
            onBusyChange={(key, busy) => setSeedanceChoiceBusy(old => {
              const next = new Set(old)
              if (busy) next.add(key); else next.delete(key)
              return next
            })} />}

          {genericPhotoMax > 0 && <div className="space-y-2">
            {genericPhotoMax > 1 && <label className="block text-xs">Количество фото для повтора
              <select aria-label="Количество фото для повтора" className="mt-1 w-full rounded border border-border bg-background px-2 py-1"
                value={genericPhotoReferenceCount} onChange={event => setGenericPhotoReferenceCount(Number(event.target.value))} disabled={submitting}>
                {Array.from({ length: genericPhotoMax }, (_, index) => index + 1).map(count => <option key={count} value={count}>{count}</option>)}
              </select>
            </label>}
            <p className="text-xs text-muted-foreground">Количество применяется при добавлении вариантов фото.</p>
            <TrendPhotoChoiceEditor modelLabel={selectedTrendImageModel?.label || selectedTrendVideoModel?.label || model}
              keyPrefix="generic_photo_" slotLabelOffset={1} privatePreview slots={genericPhotoSlots} fields={genericPhotoFields}
              maxFields={Math.max(0, 6 - userFields.length)} disabled={submitting}
              onChange={setGenericPhotoFields} onBusyChange={(key, busy) => setBusyGenericPhotoFields(old => {
                const next = new Set(old)
                if (busy) next.add(key); else next.delete(key)
                return next
              })} />
          </div>}
          {model !== 'genjutsu' && (!isWanUpload || wanScalarFieldsAvailable) && <div className="space-y-3 rounded-2xl border border-border/50 bg-secondary/25 p-3">
            <div>
              <p className="text-xs font-semibold text-foreground">Поля шаблона</p>
              <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                Выберите только то, что пользователь сможет поменять. При повторе он увидит пустые поля с этими названиями и введёт свои значения. Остальное бот соберёт сам.
              </p>
            </div>

            <div className="flex flex-wrap gap-2">
              {TEMPLATE_FIELD_PRESETS.map((preset) => {
                const active = userFields.some((field) => field.key.toLowerCase() === preset.toLowerCase())
                return (
                  <button
                    key={preset}
                    type="button"
                    disabled={submitting || active || userFields.length >= scalarFieldLimit}
                    onClick={() => addUserField(preset)}
                    className="rounded-full border border-border/60 bg-background/55 px-3 py-1.5 text-[11px] text-foreground transition hover:border-gold/40 disabled:cursor-default disabled:opacity-40"
                  >
                    + {preset}
                  </button>
                )
              })}
            </div>

            <div className="flex gap-2">
              <input
                value={customFieldName}
                disabled={submitting}
                onChange={(event) => setCustomFieldName(event.target.value.slice(0, 48))}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault()
                    addUserField(customFieldName)
                  }
                }}
                placeholder="Другое поле, например: Цвет волос"
                className="h-10 min-w-0 flex-1 rounded-lg border border-border/60 bg-background/55 px-3 text-sm text-foreground outline-none focus:border-gold/50"
              />
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={submitting || !customFieldName.trim() || userFields.length >= scalarFieldLimit}
                onClick={() => addUserField(customFieldName)}
              >
                <Plus className="h-3.5 w-3.5" />
                Добавить
              </Button>
            </div>

            {userFields.length ? (
              <div className="space-y-2">
                {userFields.map((field) => (
                  <div key={field.key} className="space-y-2 rounded-xl border border-border/50 bg-background/45 p-3">
                    <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-[10px] uppercase tracking-wide text-muted-foreground">Название поля</p>
                      <p className="mt-0.5 truncate text-sm font-medium text-foreground">{field.label}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => removeUserField(field.key)}
                      disabled={submitting}
                      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border/60 bg-secondary/40 text-muted-foreground hover:text-destructive"
                      aria-label={`Удалить поле ${field.label}`}
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                    </div>
                    {wanScalarFieldsAvailable && <label className="block space-y-1 text-xs text-muted-foreground">
                      <span>Тип поля</span>
                      <select aria-label={'Тип поля ' + field.label} value={field.type} disabled={submitting}
                        onChange={event => setUserFields(current => current.map(item => item.key === field.key
                          ? { ...item, type: event.target.value as TrendUserField['type'] } : item))}
                        className="h-10 w-full rounded-lg border border-border/60 bg-background/55 px-3 text-sm text-foreground">
                        <option value="text">Текст</option>
                        <option value="number">Число</option>
                        <option value="date">Дата</option>
                      </select>
                    </label>}
                    <label className="block space-y-1 text-xs text-muted-foreground">
                      <span>Исходное значение в скрытом промпте{wanScalarFieldsAvailable ? ' (обязательно)' : ' (необязательно)'}</span>
                      <input
                        aria-label={'Исходное значение для ' + field.label}
                        value={field.original_value || ''}
                        maxLength={160}
                        disabled={submitting}
                        onChange={(event) => setUserFields((current) => current.map((item) =>
                          item.key === field.key ? { ...item, original_value: event.target.value } : item,
                        ))}
                        placeholder="Например, 37"
                        className="h-10 w-full rounded-lg border border-border/60 bg-background/55 px-3 text-base text-foreground outline-none focus:border-gold/50"
                      />
                    </label>
                    <p className="text-[10px] leading-relaxed text-muted-foreground">
                      Введите значение, которое написано в исходном сценарии. Пользователь увидит только название поля и введёт своё число или текст.
                    </p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-[11px] text-muted-foreground">Если пользователь ничего менять не должен — оставьте блок пустым.</p>
            )}
          </div>}

          {isWanUpload ? null : model !== 'genjutsu' ? <Textarea
            value={promptText}
            onChange={(event) => setPromptText(event.target.value)}
            placeholder="Скрытый prompt, который подставится при повторе"
            className="min-h-[150px] resize-none bg-secondary/50"
            maxLength={30000}
          /> : <div className="rounded-xl border border-border/50 bg-secondary/25 p-3 text-xs text-muted-foreground">Скрытый prompt, пользовательские поля и fixed-референсы берутся из приватного Genjutsu-рецепта.</div>}

          {catalog && catalog.some((cat) => typeof cat.id === 'number') ? (
            <fieldset className="space-y-2 rounded-xl border border-border/50 bg-secondary/25 p-3">
              <legend className="text-xs font-semibold">Разместить в категориях</legend>
              <div className="flex flex-wrap gap-2">
                {catalog.filter((cat): cat is ShowcaseCategory & { id: number } => typeof cat.id === 'number').map((cat) => (
                  <label key={cat.id} className="flex min-h-10 items-center gap-2 rounded-lg border border-border/60 bg-background/50 px-3 text-xs">
                    <input
                      type="checkbox"
                      checked={newTrendCategories.includes(cat.id)}
                      onChange={(e) => setNewTrendCategories((current) =>
                        e.target.checked
                          ? [...current, cat.id]
                          : current.filter((value) => value !== cat.id),
                      )}
                      className="accent-amber-400"
                    />
                    {cat.emoji} {cat.title}
                  </label>
                ))}
              </div>
              <p className="text-[11px] text-muted-foreground">Тренд можно разместить в нескольких папках.</p>
            </fieldset>
          ) : null}

          <Button
            type="button"
            className="w-full bg-gold text-primary-foreground hover:bg-gold/90"
            disabled={submitting || uploadingPreview || uploadingOwnReferences || seedanceChoiceBusy.size > 0 || busyWanPhotoFields.size > 0 || busyGenericPhotoFields.size > 0 || (isWanUpload && (Boolean(wanPublicationIssue) || !validWanDraft || validWanDraft.busy || !!validWanDraft.issue || !validWanDraft.recipe.prompt.trim()))}
            onClick={() => void handleCreate()}
          >
            {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
            Опубликовать тренд
          </Button>
          </fieldset>
        </section>
      ) : null}

      {error ? (
        <div className="rounded-xl border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">
          {error}
        </div>
      ) : null}

      {catalogError ? (
        <div className="rounded-xl border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">
          <p>{catalogError}</p>
          <Button type="button" variant="secondary" size="sm"
            className="mt-3" onClick={() => { void refreshCatalog() }}>
            Повторить загрузку трендов
          </Button>
        </div>
      ) : null}

      {(catalogLoading && !catalog?.length) || (catalog === null && loading) ? (
        <div role="status" aria-label="Загружаем тренды" className="flex justify-center py-12 text-muted-foreground">
          <Loader2 className="h-6 w-6 animate-spin" />
        </div>
      ) : catalog !== null ? (
        (catalog.length > 0 || !catalogError) && <TrendShowcase
          isAdmin={isAdmin}
          refreshVersion={contentRefreshVersion}
          categories={catalog.filter((cat) => cat.is_visible)}
          onRepeat={applyTrend}
          onShare={openShareLink}
          onEdit={isAdmin ? openEditTrend : undefined}
          onRemove={isAdmin ? (trend) => { void handleRemove(trend) } : undefined}
          removingId={removingId}
        />
      ) : items.length ? (
        <div className="space-y-7">
          {renderTrendGrid(photoTrends, '🖼 Фото-тренды', false)}
          {renderTrendGrid(videoTrends, '🎬 Видео-тренды', true)}
        </div>
      ) : (
        <div className="glass rounded-2xl border border-border/50 p-8 text-center">
          <Flame className="mx-auto h-9 w-9 text-gold/70" />
          <p className="mt-3 text-sm font-medium text-foreground">Трендов пока нет</p>
          <p className="mt-1 text-xs text-muted-foreground">{isAdmin ? 'Нажмите «Добавить», чтобы опубликовать первый шаблон.' : 'Команда NEUROMIX скоро добавит новые шаблоны.'}</p>
        </div>
      )}

      <Dialog open={Boolean(sharingTrend)} onOpenChange={(open) => { if (!open) closeShareLink() }}>
        <DialogContent className="max-h-[90dvh] max-w-lg space-y-3 overflow-y-auto border-border/60 bg-background p-4">
          <DialogTitle className="pr-8 text-base">Ссылка на тренд</DialogTitle>
          <p className="line-clamp-2 text-sm text-muted-foreground">{sharingTrend?.title}</p>
          {shareLoading ? (
            <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Получаем ссылку…
            </p>
          ) : null}
          {shareError ? (
            <div className="space-y-3">
              <p role="alert" className="text-sm text-destructive">{shareError}</p>
              <Button type="button" className="min-h-11 w-full" onClick={() => {
                if (!sharingTrend) return
                void loadShareLink(sharingTrend, ++shareRequestRef.current)
              }}>
                Повторить загрузку
              </Button>
            </div>
          ) : null}
          {shareLink ? (
            <div className="space-y-3">
              <p role="status" className="text-sm">
                {shareCopyStatus === 'copied'
                  ? 'Ссылка скопирована'
                  : shareCopyStatus === 'manual'
                    ? 'Telegram не разрешил запись в буфер. Выделите ссылку долгим нажатием или используйте меню телефона.'
                    : shareCopyStatus === 'ready'
                      ? 'Ссылка готова. Для копирования на iPhone нажмите кнопку ниже.'
                      : 'Копируем ссылку…'}
              </p>
              <input
                ref={shareInputRef}
                aria-label="Ссылка на тренд"
                type="text"
                readOnly
                value={shareLink}
                onFocus={(event) => event.currentTarget.select()}
                className="block w-full min-w-0 select-text rounded-lg border border-border bg-background p-3 text-base"
              />
              <p className="text-xs text-muted-foreground">
                Если автоматическое копирование недоступно, нажмите на поле, удерживайте ссылку и выберите «Скопировать».
              </p>
              <Button
                type="button"
                className="min-h-11 w-full"
                disabled={shareCopyStatus === 'copying'}
                onClick={() => void copyShareLink()}
              >
                {shareCopyStatus === 'copied' ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                {shareCopyStatus === 'copied' ? 'Ссылка скопирована' : 'Скопировать ссылку'}
              </Button>
              {typeof navigator !== 'undefined' && typeof navigator.share === 'function' ? (
                <Button type="button" variant="outline" className="min-h-11 w-full" onClick={() => {
                  // Native sheet needs this direct tap too. Opening the share sheet
                  // is never reported as a successful clipboard copy.
                  try {
                    void navigator.share({ url: shareLink }).catch(() => setShareCopyStatus('manual'))
                  } catch {
                    setShareCopyStatus('manual')
                  }
                }}>
                  Через меню телефона
                </Button>
              ) : null}
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <Button asChild variant="outline" className="min-h-11">
                  <a href={shareLink} target="_blank" rel="noopener noreferrer"
                    onClick={(event) => {
                      if (event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
                        && tryOpenTelegramShareLink(shareLink)) event.preventDefault()
                    }}>
                    Открыть ссылку
                  </a>
                </Button>
                <Button asChild variant="outline" className="min-h-11">
                  <a href={platformForwardLink(shareLink, currentAccountPlatform()) || '#'} target="_blank" rel="noopener noreferrer"
                    onClick={(event) => {
                      const forward = platformForwardLink(shareLink, currentAccountPlatform())
                      if (forward && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
                        && tryOpenTelegramShareLink(forward)) event.preventDefault()
                    }}>
                    {currentAccountPlatform() === 'vk' ? 'Поделиться в ВК' : 'Поделиться в Telegram'}
                  </a>
                </Button>
              </div>
            </div>
          ) : null}
        </DialogContent>
      </Dialog>

      {isAdmin ? (
        <TrendCategoryManager
          open={categoryManagerOpen}
          onOpenChange={setCategoryManagerOpen}
          categories={catalog || []}
          onRefresh={refreshCatalog}
        />
      ) : null}

      <TrendRunnerDialog
        trend={trendToRun}
        open={Boolean(trendToRun && !isHiddenImageModel(trendToRun.generation_settings?.model || trendToRun.model))}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) setTrendToRun(null)
        }}
      />

      <Dialog open={Boolean(editingTrend)} onOpenChange={(open) => {
        if (!open && !uploadingEditPreview && !savingEdit) {
          setEditingTrend(null)
          setEditPreviewUrl('')
          if (editFileInputRef.current) editFileInputRef.current.value = ''
        }
      }}>
        <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto space-y-4 border-border/60 bg-background p-4">
          <DialogTitle className="pr-8 text-sm">Редактировать</DialogTitle>
          {editingTrend ? (
            <div className="space-y-4">
              <div>
                <TrendContentEditor key={editingTrend.id} trendId={editingTrend.id}
                  disabled={uploadingEditPreview || savingEdit}
                  onSaved={async (title) => {
                    setEditingTrend((current) => current?.id === editingTrend.id ? { ...current, title } : current)
                    setItems((previous) => previous.map((item) => item.id === editingTrend.id ? { ...item, title } : item))
                    setContentRefreshVersion((value) => value + 1)
                    await refreshCatalog(true)
                  }} />
                <p className="mt-1 text-xs text-muted-foreground">Загрузите новый preview. Тип фото/видео сохранится вместе с трендом.</p>
              </div>

              <div className="space-y-2">
                {(editPreviewUrl || editingTrend.preview_url) ? (
                  <div className="overflow-hidden rounded-2xl border border-border/50 bg-secondary/40">
                    {previewKindForTrend(editingTrend, isVideoTrend(editingTrend)) === 'video' ? (
                      <video
                        src={normalizeMiniAppMediaUrl(editPreviewUrl || editingTrend.preview_url || '')}
                        controls
                        data-audio-enabled="true"
                        playsInline
                        preload="metadata"
                        className="h-auto max-h-[58vh] w-full bg-black object-contain"
                      />
                    ) : (
                      <img
                        src={normalizeMiniAppMediaUrl(editPreviewUrl || editingTrend.preview_url || '')}
                        alt={editingTrend.title}
                        className="aspect-square w-full object-cover"
                      />
                    )}
                  </div>
                ) : null}

                <input
                  ref={editFileInputRef}
                  type="file"
                  accept="image/jpeg,image/png,image/webp,image/avif,video/mp4,video/webm,video/quicktime"
                  className="block w-full cursor-pointer rounded-lg border border-border/60 bg-background/80 px-3 py-2 text-sm text-foreground disabled:cursor-not-allowed disabled:opacity-60 file:mr-3 file:rounded-md file:border-0 file:bg-gold file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-primary-foreground"
                  disabled={uploadingEditPreview || savingEdit}
                  onChange={(event) => void handleEditPreviewUpload(event.target.files?.[0])}
                />
                {uploadingEditPreview ? (
                  <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    {editPreviewProgress === null || editPreviewProgress === 100 ? 'Сохраняю превью…' : `Загружаю промо-видео: ${editPreviewProgress}%`}
                  </p>
                ) : retryEditPreviewFile ? (
                  <Button type="button" variant="secondary" onClick={() => void handleEditPreviewUpload(retryEditPreviewFile)}>Повторить загрузку видео</Button>
                ) : null}
              </div>

              <Button
                type="button"
                className="w-full bg-gold text-primary-foreground hover:bg-gold/90"
                disabled={uploadingEditPreview || savingEdit}
                onClick={() => void handleSaveEdit()}
              >
                {savingEdit ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
                Готово
              </Button>
            </div>
          ) : null}
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(previewTrend)} onOpenChange={(open) => { if (!open) setPreviewTrend(null) }}>
        <DialogContent className="max-w-3xl border-border/60 bg-background p-3">
          <DialogTitle className="pr-8 text-sm">{previewTrend?.title || 'Промо-видео'}</DialogTitle>
          {previewTrend?.preview_url ? (
            <video
              src={normalizeMiniAppMediaUrl(previewTrend.preview_url)}
              poster={previewTrend.preview_poster_url ? normalizeMiniAppMediaUrl(previewTrend.preview_poster_url) : undefined}
              controls
              data-audio-enabled="true"
              loop
              playsInline
              onLoadedMetadata={(event) => rememberVideoAspectRatio(previewTrend.id, event.currentTarget)}
              style={{ aspectRatio: videoAspectRatios[previewTrend.id] || mediaAspectRatio(previewTrend.generation_settings?.ratio) }}
              className="mx-auto max-h-[78vh] max-w-full rounded-xl bg-black object-contain"
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  )
}
