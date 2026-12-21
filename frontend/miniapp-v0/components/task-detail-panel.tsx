'use client'

import { personalizationError } from '@/lib/personalization-errors'
import { GenjutsuButton } from './genjutsu-entry'
import { VkChatDelivery } from './vk-chat-delivery'
import { StudioVideoDownloadButton } from './studio-video-download'

import { useEffect, useMemo, useRef, useState } from 'react'
import { useApp } from '@/lib/app-context'
import { notifyFeedChanged } from '@/lib/feed-events'
import { cn } from '@/lib/utils'
import { 
  X, Image, Video, Clock, Check, CheckCircle2, XCircle,
  Banana, ExternalLink, Copy, RefreshCw, Headphones, UserRound, Images, BookOpen, Eye, EyeOff, ShieldAlert
} from 'lucide-react' 
import { motion, AnimatePresence } from 'framer-motion'
import { Button } from '@/components/ui/button'
import {
  publishGeneration,
  removeGenerationPrompt,
  saveGenerationPrompt,
  unpublishGeneration,
} from '@/lib/api'
import { toast } from 'sonner'
import { copyTextToClipboard } from '@/lib/clipboard'
import { tryOpenTelegramShareLink } from '@/lib/share-link-navigation'
import { normalizeMiniAppMediaUrl, videoPreviewFrameUrl } from '@/lib/media-url'
import { SeedanceTrendPublisher } from '@/components/seedance-trend-publisher'
import { Wan3TrendPublisher } from '@/components/wan3-trend-publisher'
import { isHappyWanModel } from '@/components/forms/happywan-form'
import type { TrendUserField } from '@/lib/types'
import { bindKnownPhotos, PhotoTarget } from '@/components/repeat-photo-targets'
import { RepeatImageOptionsEditor } from '@/components/repeat-image-options-editor'

const EMPTY_REFERENCE_URLS: string[] = []

function RepeatChoicesEditor({
  field,
  index,
  onChange,
}: {
  field: TrendUserField
  index: number
  onChange: (choices: string[]) => void
}) {
  // Keep iOS WebView/IME preedit text owned by the native input. A controlled
  // value can overwrite the candidate while its parent rerenders on input.
  const initialValue = useRef((field.choices || []).join(', '))
  const composing = useRef(false)
  const commit = (value: string) => {
    onChange(value
      .split(/[\n,]/)
      .map((choice) => choice.trim())
      .filter(Boolean)
      .slice(0, 12))
  }

  return (
    <input
      type="text"
      aria-label={`Варианты параметра ${index + 1}`}
      defaultValue={initialValue.current}
      placeholder="Варианты: платье, костюм, куртка"
      onCompositionStart={() => { composing.current = true }}
      onCompositionEnd={(event) => {
        composing.current = false
        commit(event.currentTarget.value)
      }}
      onChange={(event) => {
        if (!composing.current) commit(event.currentTarget.value)
      }}
      onBlur={(event) => {
        composing.current = false
        // iOS Telegram may not dispatch a final input event after composition.
        commit(event.currentTarget.value)
      }}
      className="min-h-10 rounded-md border border-border/60 bg-background px-3 text-sm text-foreground"
    />
  )
}

export function TaskDetailPanel() {
  const { state, taskDetail, isTaskDetailOpen, closeTaskDetail, updateTask, setVideoPromptPreset, setActiveTab } = useApp()
  const [publishBusy, setPublishBusy] = useState(false)
  const [imageOptionUploads, setImageOptionUploads] = useState<Record<string, boolean>>({})
  const imageOptionsBusy = Object.values(imageOptionUploads).some(Boolean)
  const [libraryBusy, setLibraryBusy] = useState(false)
  const [feedPromptVisible, setFeedPromptVisible] = useState(false)
  const [feedReferencesVisible, setFeedReferencesVisible] = useState(false)
  const [feedBlurred, setFeedBlurred] = useState(false)
  const [publicationScope, setPublicationScope] = useState<'profile' | 'feed'>('feed')
  const [adultContent, setAdultContent] = useState(false)
  const [publicationEditorOpen, setPublicationEditorOpen] = useState(false)
  const [publicationLink, setPublicationLink] = useState<string | null>(null)
  const [postShare, setPostShare] = useState<{ taskId: string; url: string } | null>(null)
  const publicationLinkInputRef = useRef<HTMLInputElement>(null)
  const [selectedReferenceImages, setSelectedReferenceImages] = useState<Set<number>>(new Set())
  const [selectedReferenceVideos, setSelectedReferenceVideos] = useState<Set<number>>(new Set())
  const [allowDownstreamRepeat, setAllowDownstreamRepeat] = useState(false)
  const [selectedRepeatReferenceImages, setSelectedRepeatReferenceImages] = useState<Set<number>>(new Set())
  const [selectedRepeatReferenceVideos, setSelectedRepeatReferenceVideos] = useState<Set<number>>(new Set())
  const [repeatUserFields, setRepeatUserFields] = useState<TrendUserField[]>([])
  const imageSlotInputs = useRef(new Map<string, HTMLSelectElement>())
  const isHappyWan = taskDetail?.model === 'happywan' || taskDetail?.model === 'happywan_prime'
  const catalogImageSlots = new Set(repeatUserFields.flatMap((field) =>
    field.image_choices?.length && field.image_slot_index !== undefined ? [field.image_slot_index] : [],
  ))
  const publicationSourceRef = useRef<{
    taskId?: string
    repeatImages: number[]
    repeatVideos: number[]
    allowDownstream?: boolean
  }>({ repeatImages: [], repeatVideos: [] })

  const publicationReferenceImages = taskDetail?.publication_reference_images
    ?? taskDetail?.request_data?.source_reference_images
    ?? taskDetail?.request_data?.reference_images
    ?? EMPTY_REFERENCE_URLS
  const publicationReferenceVideos = taskDetail?.publication_reference_videos
    ?? taskDetail?.request_data?.v_reference_videos
    ?? EMPTY_REFERENCE_URLS
  const publicationReferenceImageIndices = useMemo(
    () => taskDetail?.publication_reference_image_indices
      ?? publicationReferenceImages.map((_, index) => index),
    [taskDetail?.publication_reference_image_indices, publicationReferenceImages],
  )
  const catalogSlotIndices = taskDetail?.repeat_image_slot_indices
    ?? publicationReferenceImages.map((_, index) => publicationReferenceImageIndices[index] ?? index)
  const publicationReferenceVideoIndices = useMemo(
    () => taskDetail?.publication_reference_video_indices
      ?? publicationReferenceVideos.map((_, index) => index),
    [taskDetail?.publication_reference_video_indices, publicationReferenceVideos],
  )
  const referenceCount = publicationReferenceImages.length + publicationReferenceVideos.length
  const selectedReferenceCount = selectedReferenceImages.size + selectedReferenceVideos.size

  useEffect(() => {
    const previousSource = publicationSourceRef.current
    const taskChanged = previousSource.taskId !== taskDetail?.task_id
    const savedRepeatImages = taskDetail?.feed_repeat_reference_selection?.images ?? []
    const savedRepeatVideos = taskDetail?.feed_repeat_reference_selection?.videos ?? []
    publicationSourceRef.current = {
      taskId: taskDetail?.task_id,
      repeatImages: [...savedRepeatImages],
      repeatVideos: [...savedRepeatVideos],
      allowDownstream: taskDetail?.allow_downstream_repeat === true,
    }

    if (!taskChanged && isTaskDetailOpen && publicationEditorOpen) {
      // Polling/focus refreshes replace arrays even when their contents are equal.
      // Keep the author's active draft, but never retain unavailable/revoked refs.
      const revokedImages = new Set(
        previousSource.repeatImages.filter((index) => !savedRepeatImages.includes(index)),
      )
      if (previousSource.allowDownstream && !taskDetail?.allow_downstream_repeat) setAllowDownstreamRepeat(false)
      const revokedVideos = new Set(
        previousSource.repeatVideos.filter((index) => !savedRepeatVideos.includes(index)),
      )
      setSelectedRepeatReferenceImages((current) => {
        const retained = new Set([...current].filter((index) =>
          publicationReferenceImageIndices.includes(index) && !revokedImages.has(index),
        ))
        return retained.size === current.size ? current : retained
      })
      setSelectedRepeatReferenceVideos((current) => {
        const retained = new Set([...current].filter((index) =>
          publicationReferenceVideoIndices.includes(index) && !revokedVideos.has(index),
        ))
        return retained.size === current.size ? current : retained
      })
      return
    }

    setFeedPromptVisible(Boolean(!taskDetail?.prompt_hidden && taskDetail?.feed_prompt_visible))
    setAllowDownstreamRepeat(taskDetail?.allow_downstream_repeat === true)
    setFeedReferencesVisible(Boolean(taskDetail?.feed_references_visible))
    setFeedBlurred(Boolean(taskDetail?.feed_blurred))
    setPublicationScope(taskDetail?.publication_scope === 'profile' ? 'profile' : 'feed')
    setAdultContent(Boolean(taskDetail?.is_adult_content))
    setRepeatUserFields(bindKnownPhotos(
      taskDetail?.repeat_user_fields || [], new Set(savedRepeatImages),
      taskDetail?.repeat_photo_targets, taskDetail?.repeat_image_slot_indices,
    ))
    setImageOptionUploads({})
    const savedSelection = taskDetail?.feed_reference_selection
    setSelectedReferenceImages(new Set(savedSelection?.images ?? publicationReferenceImageIndices))
    setSelectedReferenceVideos(new Set(savedSelection?.videos ?? publicationReferenceVideoIndices))
    // Public visibility and legacy display selections never imply repeat consent.
    setSelectedRepeatReferenceImages(new Set(
      savedRepeatImages.filter((index) => publicationReferenceImageIndices.includes(index)),
    ))
    setSelectedRepeatReferenceVideos(new Set(
      savedRepeatVideos.filter((index) => publicationReferenceVideoIndices.includes(index)),
    ))
    if (taskChanged || !isTaskDetailOpen) {
      setPublicationEditorOpen(false)
      setPublicationLink(null)
      setPostShare(null)
    }
  }, [
    taskDetail?.task_id,
    taskDetail?.type,
    taskDetail?.prompt_hidden,
    taskDetail?.feed_prompt_visible,
    taskDetail?.feed_references_visible,
    taskDetail?.feed_blurred,
    taskDetail?.publication_scope,
    taskDetail?.is_adult_content,
    taskDetail?.feed_reference_selection,
    taskDetail?.feed_repeat_reference_selection,
    taskDetail?.allow_downstream_repeat,
    taskDetail?.repeat_user_fields,
    taskDetail?.repeat_photo_targets,
    taskDetail?.repeat_image_slot_indices,
    publicationReferenceImageIndices,
    publicationReferenceVideoIndices,
    publicationEditorOpen,
    isTaskDetailOpen,
  ])

  const toggleReference = (
    index: number,
    setSelected: React.Dispatch<React.SetStateAction<Set<number>>>,
  ) => {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(index)) next.delete(index)
      else next.add(index)
      return next
    })
  }

  const updateRepeatUserField = (index: number, patch: Partial<TrendUserField>) => {
    if (patch.image_slot_index !== undefined) {
      const sourceIndex = patch.image_slot_index
      setSelectedRepeatReferenceImages((current) => {
        const next = new Set(current)
        next.delete(sourceIndex)
        return next
      })
    }
    setRepeatUserFields((current) => {
      const updated = current.map((field, fieldIndex) => fieldIndex === index ? { ...field, ...patch } : field)
      return patch.image_choices || patch.label !== undefined
        ? bindKnownPhotos(updated, selectedRepeatReferenceImages, taskDetail?.repeat_photo_targets, taskDetail?.repeat_image_slot_indices) : updated
    })
  }

  const addRepeatUserField = () => {
    setRepeatUserFields((current) => {
      if (current.length >= 6) return current
      const used = new Set(current.map((field) => field.key))
      let nextIndex = 1
      while (used.has(`repeat_field_${nextIndex}`)) nextIndex += 1
      return [...current, {
        key: `repeat_field_${nextIndex}`,
        label: '',
        original_value: '',
        type: 'text',
        required: true,
        max_length: 160,
      }]
    })
  }

  const confirmPublication = (target: string) => {
    if (typeof window === 'undefined') return true
    return window.confirm(
      `Публикация в ${target}\n\n` +
        'Вы подтверждаете, что у вас есть права или согласие на исходники, результат и текст промпта.\n\n' +
        'Ответственность за опубликованный пользовательский контент несёт пользователь. Администрация бота не проводит предварительную модерацию и не отвечает за материалы, которые пользователи выкладывают самостоятельно.\n\n' +
        'Спорный материал может быть удалён по жалобе правообладателя или другого заинтересованного лица.'
    )
  }

  const handleCopyTaskId = async () => {
    if (!taskDetail || typeof navigator === 'undefined') return
    try {
      await navigator.clipboard.writeText(taskDetail.task_id)
    } catch {
      // Ignore clipboard failures in constrained webviews
    }
  }

  const handleCopyPrompt = async () => {
    if (!taskDetail?.prompt || taskDetail.prompt_hidden || typeof navigator === 'undefined') return
    try {
      await navigator.clipboard.writeText(taskDetail.prompt)
    } catch {
      // Ignore clipboard failures in constrained webviews
    }
  }

  const isPublished = Boolean(taskDetail?.is_profile_visible || taskDetail?.is_public_feed)
  const postShareUrl = postShare?.taskId === taskDetail?.task_id ? postShare?.url : null
  const canCopyPrompt = Boolean(taskDetail?.prompt && !taskDetail?.prompt_hidden)

  const handlePublish = async () => {
    if (!taskDetail || publishBusy) return
    if (isHappyWan && taskDetail.repeat_personalization_editor_enabled) {
      const unmapped = repeatUserFields.find(field => field.image_choices?.length &&
        (field.image_slot_index === undefined || !catalogSlotIndices.includes(field.image_slot_index)))
      if (unmapped) {
        imageSlotInputs.current.get(unmapped.key)?.focus()
        return
      }
    }
    const target = publicationScope === 'profile' ? 'свой профиль' : 'ленту и свой профиль'
    if (!isPublished && !confirmPublication(target)) return
    const repeatFieldsForPublication = repeatUserFields.map((field) =>
      field.image_choices?.length ? { ...field, original_value: '' } : field
    )
    setPublishBusy(true)
    try {
      const published = await publishGeneration(taskDetail.task_id, {
          promptVisible: feedPromptVisible,
          referencesVisible: feedReferencesVisible,
          referenceImageIndices: [...selectedReferenceImages].sort((left, right) => left - right),
          referenceVideoIndices: [...selectedReferenceVideos].sort((left, right) => left - right),
          repeatReferenceImageIndices: [...selectedRepeatReferenceImages].sort((left, right) => left - right),
          ...(selectedRepeatReferenceImages.size + selectedRepeatReferenceVideos.size > 0 || taskDetail.allow_downstream_repeat ? {
            allowDownstreamRepeat: selectedRepeatReferenceImages.size + selectedRepeatReferenceVideos.size > 0 && allowDownstreamRepeat,
          } : {}),
          ...(taskDetail.type === 'video' ? {
            repeatReferenceVideoIndices: [...selectedRepeatReferenceVideos].sort((left, right) => left - right),
          } : {}),
          blurred: feedBlurred,
          publicationScope,
          adultContent,
          ...(taskDetail.repeat_personalization_editor_enabled ? { repeatUserFields: repeatFieldsForPublication } : {}),
        })
        updateTask(taskDetail.task_id, {
          is_public_feed: published.publication_scope === 'feed',
          is_profile_visible: true,
          publication_scope: published.publication_scope,
          is_adult_content: Boolean(published.is_adult_content),
          feed_interactions_enabled: published.feed_interactions_enabled,
          feed_prompt_visible: feedPromptVisible,
          feed_references_visible: Boolean(published.feed_references_visible),
          feed_reference_selection: {
            images: [...selectedReferenceImages].sort((left, right) => left - right),
            videos: [...selectedReferenceVideos].sort((left, right) => left - right),
          },
          feed_repeat_reference_selection: {
            images: [...selectedRepeatReferenceImages].sort((left, right) => left - right),
            ...(taskDetail.type === 'video' ? {
              videos: [...selectedRepeatReferenceVideos].sort((left, right) => left - right),
            } : {}),
          },
          ...(taskDetail.repeat_personalization_editor_enabled ? {
            repeat_user_fields: repeatFieldsForPublication,
          } : {}),
          allow_downstream_repeat: selectedRepeatReferenceImages.size + selectedRepeatReferenceVideos.size > 0 && allowDownstreamRepeat,
          feed_blurred: Boolean(published.feed_blurred),
        })
        notifyFeedChanged(published)
        setPublicationLink(published.publication_link || null)
        setPostShare(published.telegram_post_share_url ? { taskId: taskDetail.task_id, url: published.telegram_post_share_url } : null)
        setPublicationEditorOpen(false)
        toast.success(
          published.publication_scope === 'profile'
            ? 'Опубликовано только в профиле'
            : 'Опубликовано в ленте и профиле'
        )
    } catch (e) {
      toast.error(personalizationError(e, 'Не удалось опубликовать'))
    } finally {
      setPublishBusy(false)
    }
  }

  const handleUnpublish = async () => {
    if (!taskDetail || publishBusy || !isPublished) return
    setPublishBusy(true)
    try {
      await unpublishGeneration(taskDetail.task_id)
      updateTask(taskDetail.task_id, {
        is_public_feed: false,
        is_profile_visible: false,
        publication_scope: 'private',
        repeat_user_fields: [],
        is_adult_content: false,
        allow_downstream_repeat: false,
        feed_repeat_reference_selection: { images: [], ...(taskDetail.type === 'video' ? { videos: [] } : {}) },
      })
      setSelectedRepeatReferenceImages(new Set())
      setSelectedRepeatReferenceVideos(new Set())
      setRepeatUserFields([])
      setPublicationLink(null)
      setPostShare(null)
      setPublicationEditorOpen(false)
      notifyFeedChanged()
      toast.success('Публикация убрана')
    } catch (e) {
      toast.error(personalizationError(e, 'Не удалось убрать публикацию'))
    } finally {
      setPublishBusy(false)
    }
  }

  const handleCopyPublicationLink = async () => {
    if (!publicationLink) return
    try {
      await copyTextToClipboard(publicationLink, publicationLinkInputRef.current)
      toast.success('Ссылка скопирована')
    } catch {
      // Keep the published URL usable even when the host WebView denies both APIs.
      publicationLinkInputRef.current?.focus()
      publicationLinkInputRef.current?.select()
      toast.error('Копирование заблокировано браузером', {
        description: 'Ссылка выделена ниже — скопируйте её вручную.',
      })
    }
  }

  const handleSavePrompt = async () => {
    if (!taskDetail || libraryBusy) return
    if (!taskDetail.is_prompt_library && !confirmPublication('ленту промптов')) return
    setLibraryBusy(true)
    try {
      if (taskDetail.is_prompt_library) {
        await removeGenerationPrompt(taskDetail.task_id)
        updateTask(taskDetail.task_id, { is_prompt_library: false })
        toast.success('Убрано из промптов')
      } else {
        await saveGenerationPrompt(taskDetail.task_id)
        updateTask(taskDetail.task_id, { is_prompt_library: true })
        toast.success('Промпт сохранён')
      }
    } catch (e) {
      toast.error(personalizationError(e, 'Не удалось сохранить описание'))
    } finally {
      setLibraryBusy(false)
    }
  }

  const canPublishToFeed = Boolean(
    taskDetail &&
      (taskDetail.type === 'image' || taskDetail.type === 'video')
  )
  const canSavePrompt = Boolean(
    taskDetail &&
      taskDetail.type === 'image' &&
      taskDetail.prompt_actions_allowed !== false &&
      !taskDetail.prompt_hidden
  )

  const canPublishSeedanceTrend = Boolean(
    state.user.isAdmin &&
      taskDetail &&
      taskDetail.type === 'video' &&
      taskDetail.status === 'completed' &&
      taskDetail.result_url &&
      (taskDetail.model === 'seedance_2' || taskDetail.model === 'seedance_2_5') &&
      taskDetail.prompt_actions_allowed !== false &&
      !taskDetail.prompt_hidden
  )

  return (
    <AnimatePresence>
      {isTaskDetailOpen && taskDetail && (
        <>
          {/* Backdrop */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onClick={closeTaskDetail}
            className="fixed inset-0 bg-background/80 backdrop-blur-sm z-50"
          />

          {/* Panel */}
          <motion.div
            initial={{ opacity: 0, y: '100%' }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: '100%' }}
            transition={{ 
              type: 'spring', 
              damping: 30, 
              stiffness: 300,
              mass: 0.8,
            }}
            className={cn(
              "fixed bottom-0 left-0 right-0 z-50",
              "max-h-[85vh] overflow-auto",
              "glass-strong rounded-t-3xl border-t border-border/50",
              "safe-bottom"
            )}
          >
            {/* Handle */}
            <div className="sticky top-0 z-10 flex justify-center pt-3 pb-2 bg-inherit">
              <div className="w-10 h-1 rounded-full bg-border" />
            </div>

            {/* Header */}
            <div className="flex items-center justify-between px-5 pb-4">
              <h2 className="font-serif text-xl font-semibold text-foreground">
                Детали задачи
              </h2>
              <button
                onClick={closeTaskDetail}
                className="w-8 h-8 rounded-full bg-secondary/80 flex items-center justify-center hover:bg-secondary transition-colors"
              >
                <X className="w-4 h-4 text-muted-foreground" />
              </button>
            </div>

            {/* Content */}
            <div className="px-5 pb-6 space-y-5">
              {/* Preview */}
              {taskDetail.result_url && taskDetail.status === 'completed' && taskDetail.type === 'image' && (
                <div className="relative aspect-square rounded-2xl overflow-hidden bg-secondary/50">
                  <img
                    src={taskDetail.result_url}
                    alt="Результат"
                    className="w-full h-full object-cover"
                  />
                </div>
              )}

              {taskDetail.result_url && taskDetail.status === 'completed' && taskDetail.type === 'video' && (
                <div className="relative aspect-video rounded-2xl overflow-hidden bg-secondary/50">
                  <video
                    src={taskDetail.result_url}
                    className="w-full h-full object-cover"
                    controls
                    playsInline
                  />
                </div>
              )}

              {taskDetail.status === 'completed' && taskDetail.type === 'video' && taskDetail.video_download && (
                <StudioVideoDownloadButton key={`studio-download:${taskDetail.task_id}`} download={taskDetail.video_download} />
              )}

              {taskDetail.result_url && taskDetail.status === 'completed' && (taskDetail.type === 'audio' || taskDetail.type === 'character') && (
                <div className="rounded-2xl border border-border/50 bg-secondary/50 p-4">
                  <p className="mb-2 text-xs text-muted-foreground">
                    {taskDetail.type === 'audio' ? 'Audio ID' : 'Character ID'}
                  </p>
                  <code className="block break-all font-mono text-sm text-foreground">
                    {taskDetail.result_url}
                  </code>
                </div>
              )}

              {/* Pending state */}
              {taskDetail.status === 'pending' && (
                <div className="relative aspect-video rounded-2xl overflow-hidden bg-secondary/50 flex flex-col items-center justify-center">
                  <div className="w-16 h-16 rounded-2xl bg-gold/10 flex items-center justify-center mb-4">
                    <RefreshCw className="w-8 h-8 text-gold animate-spin" />
                  </div>
                  <p className="text-sm font-medium text-foreground mb-1">
                    Генерация в процессе
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Статус обновляется автоматически
                  </p>
                </div>
              )}

              {/* Info grid */}
              {taskDetail.type === 'image' && taskDetail.status === 'completed' && taskDetail.result_url
                ? <VkChatDelivery key={`vk-chat-delivery:${taskDetail.task_id}`} taskId={taskDetail.task_id} /> : null}
              {taskDetail.type === 'video' && taskDetail.status === 'completed' && (
                <GenjutsuButton taskId={taskDetail.task_id} compact />
              )}
              {state.user.isAdmin && (taskDetail.model === 'wan_3_prime' || taskDetail.model === 'wan_3' || isHappyWanModel(taskDetail.model)) && taskDetail.status === 'completed' && taskDetail.prompt_actions_allowed !== false ? (
                <Wan3TrendPublisher key={`wan-trend-publisher:${taskDetail.task_id}`} taskId={taskDetail.task_id} />
              ) : null}
              {(taskDetail.model === 'wan_3_prime' || taskDetail.model === 'wan_3') && taskDetail.status !== 'pending' ? (
                  <Button type="button" variant="outline" className="w-full" onClick={() => {
                    setVideoPromptPreset({ title: 'Повтор Wan 3.0', prompt: '', model: taskDetail.model, wan3OwnerTaskId: taskDetail.task_id })
                    closeTaskDetail()
                    setActiveTab(2)
                  }}>Повторить Wan со всеми настройками</Button>
              ) : null}
              <div className="grid grid-cols-2 gap-3">
                <InfoItem 
                  label="Модель" 
                  value={taskDetail.model_label} 
                />
                <InfoItem 
                  label="Тип" 
                  value={
                    taskDetail.type === 'image'
                      ? 'Фото'
                      : taskDetail.type === 'audio'
                        ? 'Audio ID'
                        : taskDetail.type === 'character'
                          ? 'Character ID'
                          : 'Видео'
                  }
                  icon={taskDetail.type === 'image' ? Image : taskDetail.type === 'audio' ? Headphones : taskDetail.type === 'character' ? UserRound : Video}
                />
                <InfoItem 
                  label="Формат" 
                  value={taskDetail.aspect_ratio} 
                />
                <InfoItem 
                  label="Статус" 
                  value={
                    taskDetail.status === 'pending' ? 'В обработке' :
                    taskDetail.status === 'completed' ? 'Готово' : 'Ошибка'
                  }
                  icon={
                    taskDetail.status === 'pending' ? Clock :
                    taskDetail.status === 'completed' ? CheckCircle2 : XCircle
                  }
                  statusColor={
                    taskDetail.status === 'pending' ? 'text-gold' :
                    taskDetail.status === 'completed' ? 'text-success' : 'text-destructive'
                  }
                />
                <InfoItem 
                  label="Стоимость" 
                  value={`${taskDetail.cost}`}
                  icon={Banana}
                  statusColor="text-gold"
                />
                <InfoItem
                  label="Фото-референсы"
                  value={`${publicationReferenceImages.length}`}
                />
                {taskDetail.type === 'video' || publicationReferenceVideos.length > 0 ? (
                  <InfoItem
                    label="Видео-референсы"
                    value={`${publicationReferenceVideos.length}`}
                  />
                ) : null}
                {taskDetail.duration && (
                  <InfoItem 
                    label="Длительность" 
                    value={`${taskDetail.duration} сек.`} 
                  />
                )}
              </div>

              {/* Task ID */}
              <div className="flex items-center gap-2 p-3 rounded-xl bg-secondary/50">
                <span className="text-xs text-muted-foreground">Номер работы:</span>
                <code className="text-xs text-foreground font-mono flex-1 truncate">
                  {taskDetail.task_id}
                </code>
                <button
                  onClick={handleCopyTaskId}
                  className="text-muted-foreground hover:text-foreground transition-colors"
                >
                  <Copy className="w-4 h-4" />
                </button>
              </div>

              {/* Prompt */}
              <div>
                <div className="mb-2 flex items-center justify-between gap-2">
                  <h3 className="text-sm font-medium text-foreground">Промпт</h3>
                  {canCopyPrompt ? (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      className="h-8 px-3"
                      onClick={handleCopyPrompt}
                    >
                      <Copy className="mr-2 h-4 w-4" />
                      Скопировать
                    </Button>
                  ) : null}
                </div>
                <p className="text-sm text-muted-foreground leading-relaxed p-3 rounded-xl bg-secondary/50 whitespace-pre-wrap break-words">
                  {taskDetail.prompt_hidden ? 'Описание автора скрыто. Работу можно опубликовать и повторить.' : taskDetail.prompt || '—'}
                </p>
              </div>

              {/* Owner/admin reference inspection. Public cards never receive these raw URLs. */}
              {referenceCount > 0 ? (
                <div>
                  <h3 className="mb-2 text-sm font-medium text-foreground">
                    Референсы ({referenceCount})
                  </h3>
                  <div className="flex gap-2 overflow-x-auto pb-2">
                    {publicationReferenceImages.map((url, index) => {
                      const mediaUrl = normalizeMiniAppMediaUrl(url)
                      return <a
                        key={`detail-image-${publicationReferenceImageIndices[index] ?? index}`}
                        href={mediaUrl}
                        target="_blank"
                        rel="noreferrer"
                        aria-label={`Открыть фото-референс ${index + 1}`}
                        className="h-20 w-20 flex-shrink-0 overflow-hidden rounded-xl bg-secondary/50"
                      >
                        <img src={mediaUrl} alt="" className="h-full w-full object-cover" />
                      </a>
                    })}
                    {publicationReferenceVideos.map((url, index) => {
                      const mediaUrl = normalizeMiniAppMediaUrl(url)
                      return <div
                        key={`detail-video-${publicationReferenceVideoIndices[index] ?? index}`}
                        className="w-32 flex-shrink-0 overflow-hidden rounded-xl bg-secondary/50"
                      >
                        <video
                          src={videoPreviewFrameUrl(mediaUrl)}
                          muted
                          playsInline
                          controls
                          preload="metadata"
                          aria-label={`Видео-референс ${index + 1}`}
                          className="h-20 w-full bg-black object-cover"
                        />
                        <a
                          href={mediaUrl}
                          target="_blank"
                          rel="noreferrer"
                          aria-label={`Открыть видео-референс ${index + 1}`}
                          className="block px-2 py-1 text-center text-[10px] text-cyan"
                        >
                          Открыть
                        </a>
                      </div>
                    })}
                  </div>
                </div>
              ) : null}

              {/* Actions */}
              {taskDetail.status === 'completed' && taskDetail.result_url && (
                <div className="space-y-2">
                  {canPublishSeedanceTrend ? <SeedanceTrendPublisher task={taskDetail} /> : null}
                  {canPublishToFeed && publicationEditorOpen ? (
                <div className="rounded-xl border border-border/50 bg-secondary/35 p-3">
                  <p className="mb-3 text-sm font-semibold text-foreground">Куда опубликовать?</p>
                  <div className="mb-3 grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      disabled={adultContent}
                      onClick={() => setPublicationScope('feed')}
                      className={cn(
                        'rounded-lg border px-3 py-2 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45',
                        publicationScope === 'feed'
                          ? 'border-cyan/40 bg-cyan/10 text-cyan'
                          : 'border-border/50 bg-background/40 text-muted-foreground'
                      )}
                    >
                      Лента и профиль
                    </button>
                    <button
                      type="button"
                      onClick={() => setPublicationScope('profile')}
                      className={cn(
                        'rounded-lg border px-3 py-2 text-xs font-medium transition-colors',
                        publicationScope === 'profile'
                          ? 'border-cyan/40 bg-cyan/10 text-cyan'
                          : 'border-border/50 bg-background/40 text-muted-foreground'
                      )}
                    >
                      Только профиль
                    </button>
                  </div>
                  {taskDetail.type === 'image' ? (
                    <button
                      type="button"
                      onClick={() => {
                        setAdultContent((current) => {
                          const next = !current
                          if (next) {
                            setPublicationScope('profile')
                          }
                          return next
                        })
                      }}
                      className={cn(
                        'mb-3 flex w-full items-start gap-2 rounded-lg border p-3 text-left transition-colors',
                        adultContent
                          ? 'border-destructive/40 bg-destructive/10 text-destructive'
                          : 'border-border/50 bg-background/40 text-muted-foreground'
                      )}
                    >
                      <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
                      <span>
                        <span className="block text-xs font-semibold">Контент 18+</span>
                        <span className="mt-0.5 block text-[11px] leading-relaxed">
                          Публикуется только в профиле. Blur включается отдельно по вашему выбору.
                        </span>
                      </span>
                    </button>
                  ) : null}
                  <h3 className="mb-2 text-xs font-semibold text-foreground">Что показать в публикации</h3>
                  <div className="grid grid-cols-3 gap-2">
                        <button
                          type="button"
                          disabled={taskDetail.prompt_hidden}
                          onClick={() => setFeedPromptVisible((prev) => !prev)}
                          className={cn(
                            'flex h-10 items-center justify-center gap-2 rounded-lg border px-3 text-xs font-medium transition-colors',
                            feedPromptVisible
                              ? 'border-cyan/40 bg-cyan/10 text-cyan'
                              : 'border-border/50 bg-background/40 text-muted-foreground'
                          )}
                        >
                          {feedPromptVisible ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
                          Описание
                        </button>
                        <button
                          type="button"
                          disabled={referenceCount === 0}
                          onClick={() => setFeedReferencesVisible((prev) => !prev)}
                          className={cn(
                            'flex h-10 items-center justify-center gap-2 rounded-lg border px-3 text-xs font-medium transition-colors disabled:opacity-50',
                            feedReferencesVisible
                              ? 'border-cyan/40 bg-cyan/10 text-cyan'
                              : 'border-border/50 bg-background/40 text-muted-foreground'
                          )}
                        >
                          {feedReferencesVisible ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
                          Рефы {referenceCount ? `(${feedReferencesVisible ? selectedReferenceCount : referenceCount})` : ''}
                        </button>
                        <button
                          type="button"
                          onClick={() => setFeedBlurred((prev) => !prev)}
                          className={cn(
                            'flex h-10 items-center justify-center gap-2 rounded-lg border px-3 text-xs font-medium transition-colors',
                            feedBlurred
                              ? 'border-cyan/40 bg-cyan/10 text-cyan'
                              : 'border-border/50 bg-background/40 text-muted-foreground'
                          )}
                        >
                          {feedBlurred ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                          Blur
                        </button>
                      </div>
                  {feedReferencesVisible && referenceCount > 0 ? (
                    <div className="mt-3 rounded-lg border border-border/50 bg-background/30 p-2.5">
                      <div className="mb-2 flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                        <span>Референсы в публикации</span>
                        <span>{selectedReferenceCount} из {referenceCount}</span>
                      </div>
                      <div className="flex gap-2 overflow-x-auto pb-1">
                        {publicationReferenceImages.map((url, index) => {
                          const sourceIndex = publicationReferenceImageIndices[index]
                          const selected = selectedReferenceImages.has(sourceIndex)
                          const mediaUrl = normalizeMiniAppMediaUrl(url)
                          return (
                            <div key={`image-${index}`} className={cn('relative h-20 w-20 shrink-0 overflow-hidden rounded-lg border', selected ? 'border-cyan/50' : 'border-border/40 opacity-45')}>
                              <img src={mediaUrl} alt={`Фото-референс ${index + 1}`} className="h-full w-full object-cover" />
                              <button
                                type="button"
                                aria-label={`${selected ? 'Исключить' : 'Вернуть'} фото-референс ${index + 1}`}
                                onClick={() => toggleReference(sourceIndex, setSelectedReferenceImages)}
                                className="absolute right-1 top-1 flex h-6 w-6 items-center justify-center rounded-full bg-background/85 text-foreground"
                              >
                                {selected ? <X className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                              </button>
                            </div>
                          )
                        })}
                        {publicationReferenceVideos.map((url, index) => {
                          const sourceIndex = publicationReferenceVideoIndices[index]
                          const selected = selectedReferenceVideos.has(sourceIndex)
                          const mediaUrl = normalizeMiniAppMediaUrl(url)
                          return (
                            <div key={`video-${index}`} className={cn('relative h-20 w-28 shrink-0 overflow-hidden rounded-lg border bg-secondary/60', selected ? 'border-cyan/50' : 'border-border/40 opacity-45')}>
                              <video src={videoPreviewFrameUrl(mediaUrl)} aria-label={`Видео-референс ${index + 1}`} muted playsInline preload="metadata" className="h-full w-full object-cover" />
                              <button
                                type="button"
                                aria-label={`${selected ? 'Исключить' : 'Вернуть'} видео-референс ${index + 1}`}
                                onClick={() => toggleReference(sourceIndex, setSelectedReferenceVideos)}
                                className="absolute right-1 top-1 flex h-6 w-6 items-center justify-center rounded-full bg-background/85 text-foreground"
                              >
                                {selected ? <X className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                              </button>
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  ) : null}
                  {(taskDetail.type === 'image' || taskDetail.type === 'video') ? (
                    <div
                      role="group"
                      aria-labelledby="repeat-reference-permission-heading"
                      className="mt-3 rounded-lg border border-border/50 bg-background/30 p-3"
                    >
                      <h3 id="repeat-reference-permission-heading" className="text-xs font-semibold text-foreground">
                        Референсы для повторов
                      </h3>
                      <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                        Выберите {taskDetail.type === 'video' ? 'фото и видео' : 'фото'}, которые разрешаете использовать при чужих повторах.
                        При повторе исходные файлы не показываются. Их показ в публикации настраивается отдельно выше.
                      </p>
                      {referenceCount > 0 ? (
                        <div className="mt-3 flex gap-2 overflow-x-auto pb-1">
                          {publicationReferenceImages.map((url, index) => {
                            const sourceIndex = publicationReferenceImageIndices[index]
                            const selected = selectedRepeatReferenceImages.has(sourceIndex)
                            const mediaUrl = normalizeMiniAppMediaUrl(url)
                            return (
                              <button
                                key={`repeat-image-${sourceIndex}`}
                                type="button"
                                role="checkbox"
                                aria-label={`Фото-референс ${index + 1} для повторов`}
                                aria-checked={selected}
                                disabled={publishBusy || catalogImageSlots.has(sourceIndex)}
                                onClick={() => toggleReference(sourceIndex, setSelectedRepeatReferenceImages)}
                                className={cn(
                                  'relative h-20 w-20 shrink-0 overflow-hidden rounded-lg border-2 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan disabled:cursor-not-allowed disabled:opacity-50',
                                  selected ? 'border-cyan' : 'border-border/50',
                                )}
                              >
                                <img src={mediaUrl} alt="" className="h-full w-full object-cover" />
                                <span className={cn(
                                  'absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full border bg-background/90',
                                  selected ? 'border-cyan text-cyan' : 'border-border text-muted-foreground',
                                )}>
                                  {selected ? <Check className="h-4 w-4" /> : null}
                                </span>
                              </button>
                            )
                          })}
                          {(taskDetail.type === 'video' ? publicationReferenceVideos : []).map((url, index) => {
                            const sourceIndex = publicationReferenceVideoIndices[index]
                            const selected = selectedRepeatReferenceVideos.has(sourceIndex)
                            const mediaUrl = normalizeMiniAppMediaUrl(url)
                            return (
                              <button
                                key={`repeat-video-${sourceIndex}`}
                                type="button"
                                role="checkbox"
                                aria-label={`Видео-референс ${index + 1} для повторов`}
                                aria-checked={selected}
                                disabled={publishBusy}
                                onClick={() => toggleReference(sourceIndex, setSelectedRepeatReferenceVideos)}
                                className={cn(
                                  'relative h-20 w-28 shrink-0 overflow-hidden rounded-lg border-2 bg-secondary/60 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan disabled:cursor-not-allowed disabled:opacity-50',
                                  selected ? 'border-cyan' : 'border-border/50',
                                )}
                              >
                                <video src={videoPreviewFrameUrl(mediaUrl)} muted playsInline preload="metadata" className="h-full w-full object-cover" />
                                <span className={cn(
                                  'absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full border bg-background/90',
                                  selected ? 'border-cyan text-cyan' : 'border-border text-muted-foreground',
                                )}>
                                  {selected ? <Check className="h-4 w-4" /> : null}
                                </span>
                              </button>
                            )
                          })}
                        </div>
                      ) : (
                        <p className="mt-2 text-[11px] text-muted-foreground">
                          Нет файлов, которые можно выбрать для передачи. Это не означает отказ автора.
                          Если работа создана без референсов, при доступном повторе файлы не нужны.
                        </p>
                      )}
                      {selectedRepeatReferenceImages.size + selectedRepeatReferenceVideos.size > 0 ? (
                        <label className="mt-2 flex min-h-11 items-center gap-2 text-xs">
                          <input type="checkbox" checked={allowDownstreamRepeat} disabled={publishBusy}
                            onChange={(event) => setAllowDownstreamRepeat(event.target.checked)} />
                          <span>Разрешить использовать оригиналы при повторах по цепочке. Это касается только выбранных файлов и не позволяет их смотреть или скачивать.</span>
                        </label>
                      ) : null}
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                        <span className="text-muted-foreground" aria-live="polite">
                          {selectedRepeatReferenceImages.size + selectedRepeatReferenceVideos.size > 0
                            ? `Для повторов выбрано: ${selectedRepeatReferenceImages.size + selectedRepeatReferenceVideos.size}`
                            : 'Файлы для передачи не выбраны'}
                        </span>
                        {selectedRepeatReferenceImages.size + selectedRepeatReferenceVideos.size > 0 ? (
                          <button
                            type="button"
                            disabled={publishBusy}
                            onClick={() => {
                              setSelectedRepeatReferenceImages(new Set())
                              setSelectedRepeatReferenceVideos(new Set())
                            }}
                            className="min-h-9 rounded-md px-2 text-cyan disabled:opacity-50"
                          >
                            Снять выбор
                          </button>
                        ) : null}
                      </div>
                      <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                        Чтобы отозвать разрешение для будущих повторов, снимите выбор и сохраните публикацию.
                      </p>
                    </div>
                  ) : null}
                  {taskDetail.repeat_personalization_editor_enabled ? (
                    <div className="mt-3 space-y-3 rounded-lg border border-gold/30 bg-gold/10 p-3">
                      <div>
                        <h3 className="text-xs font-semibold text-foreground">Что можно изменить при повторе</h3>
                        <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                          Выберите, что можно менять при повторе: например, одежду или предмет. {taskDetail.repeat_image_choices_supported
                            ? 'Загруженные варианты станут доступны после сохранения публикации. Исходные фото останутся закрыты, если вы их отдельно не разрешили.'
                            : 'Для этой работы доступны только текстовые варианты.'} Для текста укажите слова, которые нужно заменить.
                        </p>
                      </div>
                      {repeatUserFields.map((field, index) => (
                        <div key={field.key} className="grid gap-2 rounded-lg border border-border/50 bg-background/40 p-2 sm:grid-cols-[1fr_1fr_1.2fr_auto]">
                          <input
                            aria-label={`Название параметра ${index + 1}`}
                            value={field.label}
                            maxLength={64}
                            placeholder="Например: Одежда"
                            onChange={(event) => updateRepeatUserField(index, { label: event.target.value })}
                            className="min-h-10 rounded-md border border-border/60 bg-background px-3 text-sm text-foreground"
                          />
                          {!field.image_choices?.length ? <RepeatChoicesEditor
                            key={`${taskDetail.task_id}:text:${field.key}`}
                            field={field}
                            index={index}
                            onChange={(choices) => updateRepeatUserField(index, { choices })}
                          /> : null}
                          {!field.image_choices?.length ? <input
                            aria-label={`Исходный фрагмент ${index + 1}`}
                            value={field.original_value || ''}
                            maxLength={160}
                            placeholder="Слова из описания, например: синее пальто"
                            onChange={(event) => updateRepeatUserField(index, { original_value: event.target.value })}
                            className="min-h-10 rounded-md border border-border/60 bg-background px-3 text-sm text-foreground"
                          /> : null}
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            aria-label={`Удалить параметр ${index + 1}`}
                            disabled={imageOptionsBusy}
                            onClick={() => setRepeatUserFields((current) => current.filter((_, fieldIndex) => fieldIndex !== index))}
                          >
                            <X className="h-4 w-4" />
                          </Button>
                          {taskDetail.type === 'video' && field.image_choices?.length && catalogSlotIndices.length > 0 ? (
                            <div className="col-span-full min-w-0 space-y-2 text-xs text-muted-foreground">
                              <p>Какое фото заменяет «{field.label || 'этот вариант'}»?</p>
                              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                                {catalogSlotIndices.map(slotIndex => {
                                  const hint = taskDetail.repeat_photo_targets?.find(item => item.index === slotIndex)
                                  const position = publicationReferenceImageIndices.indexOf(slotIndex)
                                  const url = position >= 0 ? publicationReferenceImages[position] : undefined
                                  return <PhotoTarget key={slotIndex} index={slotIndex} label={hint?.label}
                                    url={url || hint?.preview} selected={field.image_slot_index === slotIndex}
                                    disabled={(isHappyWan && selectedRepeatReferenceImages.has(slotIndex))
                                      || (catalogImageSlots.has(slotIndex) && field.image_slot_index !== slotIndex)}
                                    choose={() => updateRepeatUserField(index, { image_slot_index: slotIndex })} />
                                })}
                              </div>
                              <select aria-label={`Фото для варианта ${field.label || index + 1}`}
                                ref={(node) => {
                                  if (node) imageSlotInputs.current.set(field.key, node)
                                  else imageSlotInputs.current.delete(field.key)
                                }}
                                required={isHappyWan}
                                value={field.image_slot_index ?? ''}
                                onChange={(event) => updateRepeatUserField(index, {
                                  image_slot_index: event.target.value === '' ? undefined : Number(event.target.value),
                                })}
                                className="block min-h-11 w-full rounded-lg border border-border bg-background px-3 text-base text-foreground">
                                <option value="">{isHappyWan
                                  ? 'Выберите фото' : 'Автоматически — последние доступные фото'}</option>
                                {catalogSlotIndices.map(slotIndex => (
                                  <option key={slotIndex} value={slotIndex}
                                    disabled={(isHappyWan && selectedRepeatReferenceImages.has(slotIndex))
                                      || repeatUserFields.some((other, otherIndex) => otherIndex !== index
                                        && Boolean(other.image_choices?.length) && other.image_slot_index === slotIndex)}>
                                    Фото {slotIndex + 1}
                                  </option>
                                ))}
                              </select>
                              {isHappyWan && (field.image_slot_index === undefined || !catalogSlotIndices.includes(field.image_slot_index)) ? (
                                <span className="block text-foreground">Выберите номер фото, чтобы опубликовать варианты.</span>
                              ) : null}
                            </div>
                          ) : null}
                          {taskDetail.repeat_image_choices_supported ? <RepeatImageOptionsEditor key={`${taskDetail.task_id}:${field.key}`} field={field}
                            privatePreview={isHappyWan}
                            uploadUnavailable={isHappyWan && !catalogSlotIndices.length}
                            onChange={patch => updateRepeatUserField(index, patch)}
                            onBusyChange={busy => setImageOptionUploads(current => ({ ...current, [field.key]: busy }))} /> : null}
                        </div>
                      ))}
                      <Button type="button" variant="outline" size="sm" disabled={repeatUserFields.length >= 6} onClick={addRepeatUserField}>
                        Добавить параметр
                      </Button>
                    </div>
                  ) : null}
                  <div className="mt-3 grid gap-2">
                    <Button type="button" disabled={publishBusy || imageOptionsBusy} onClick={handlePublish}>
                      {publishBusy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Images className="h-4 w-4" />}
                      {isPublished ? 'Сохранить публикацию' : 'Опубликовать'}
                    </Button>
                    {isPublished ? (
                      <Button type="button" variant="outline" disabled={publishBusy} onClick={handleUnpublish}>
                        Убрать публикацию
                      </Button>
                    ) : null}
                  </div>
                    </div>
                  ) : null}
                  {publicationLink ? (
                    <div className="grid grid-cols-2 gap-2 rounded-xl border border-border/50 bg-secondary/35 p-2">
                      <Button asChild type="button" variant="secondary" size="sm">
                        <a href={publicationLink} target="_blank" rel="noreferrer">
                          <ExternalLink className="h-4 w-4" />
                          Открыть
                        </a>
                      </Button>
                      <Button type="button" variant="secondary" size="sm" onClick={handleCopyPublicationLink}>
                        <Copy className="h-4 w-4" />
                        Скопировать
                      </Button>
                      {postShareUrl && isPublished ? (
                        <Button asChild size="sm" variant="outline" className="col-span-2 min-h-10">
                          <a href={postShareUrl} target="_blank" rel="noreferrer" onClick={(event) => {
                            if (tryOpenTelegramShareLink(postShareUrl)) event.preventDefault()
                          }}>Поделиться</a>
                        </Button>
                      ) : null}
                      <input
                        ref={publicationLinkInputRef}
                        aria-label="Ссылка на публикацию"
                        type="text"
                        readOnly
                        value={publicationLink}
                        onFocus={(event) => event.currentTarget.select()}
                        onClick={(event) => event.currentTarget.select()}
                        className="col-span-2 w-full min-w-0 rounded-md border border-border/60 bg-background px-3 py-2 text-sm text-foreground"
                      />
                    </div>
                  ) : null}
                  {(canPublishToFeed || canSavePrompt) && (
                    <div className={cn('grid gap-2', canSavePrompt ? 'grid-cols-2' : 'grid-cols-1')}>
                      {canPublishToFeed ? (
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={publishBusy}
                        onClick={() => setPublicationEditorOpen((open) => !open)}
                      >
                        <Images className="h-4 w-4" />
                        {isPublished ? 'Настроить публикацию' : 'Опубликовать'}
                      </Button>
                      ) : null}
                      {canSavePrompt ? (
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={libraryBusy}
                        onClick={handleSavePrompt}
                      >
                        {libraryBusy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <BookOpen className="h-4 w-4" />}
                        {taskDetail.is_prompt_library ? 'Убрать из промптов' : 'В промпты'}
                      </Button>
                      ) : null}
                    </div>
                  )}
                  <Button
                    asChild
                    className="w-full bg-gold hover:bg-gold/90 text-primary-foreground"
                    size="lg"
                  >
                    <a href={taskDetail.result_url} target="_blank" rel="noreferrer">
                      <ExternalLink className="w-4 h-4 mr-2" />
                      Открыть оригинал
                    </a>
                  </Button>
                </div>
              )}

              {/* Time */}
              <p className="text-center text-xs text-muted-foreground">
                Создано: {new Date(taskDetail.created_at).toLocaleString('ru-RU')}
              </p>
            </div>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  )
}

function InfoItem({ 
  label, 
  value, 
  icon: Icon,
  statusColor,
}: { 
  label: string
  value: string
  icon?: React.ComponentType<{ className?: string }>
  statusColor?: string
}) {
  return (
    <div className="p-3 rounded-xl bg-secondary/50">
      <p className="text-xs text-muted-foreground mb-1">{label}</p>
      <div className="flex items-center gap-1.5">
        {Icon && <Icon className={cn("w-4 h-4", statusColor || "text-foreground")} />}
        <span className={cn("text-sm font-medium", statusColor || "text-foreground")}>
          {value}
        </span>
      </div>
    </div>
  )
}
