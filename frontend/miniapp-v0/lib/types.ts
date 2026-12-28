import type { HappyWanDefaults, WanTrendRecipe } from './wan3-prime-api'

export type TaskStatus = 'pending' | 'completed' | 'failed'
export type TaskType = 'image' | 'video' | 'audio' | 'character'
export type AppMode = 'locked' | 'live'
export type ScenarioType = 'text' | 'imgtxt' | 'first_last' | 'video' | 'edit' | 'file' | 'link' | 'avatar' | 'audio' | 'character'
export type UploadedFileType = 'image' | 'video' | 'audio'
export type WorkspacePanel =
  | 'assistant'
  | 'photo-prompt'
  | 'partners'
  | 'support'
  | 'more'

export interface PromptPreset {
  promptId?: number | null
  title: string
  prompt: string
  model?: string | null
  ratio?: string | null
  quality?: string | null
  sourceFeedGenId?: number | null
  imageRepeatSourceSlotCount?: number
  promptHidden?: boolean
  initialReferences?: UploadedFile[]
  repeatUserFields?: TrendUserField[]
}

export interface VideoRepeatReferenceSlots {
  version: 1
  available: boolean
  /** Required for available recipes; derived by the server pricing policy. */
  cost_multiplier?: number
  /** Final server quotes for the retained Seedance quality, including video references. */
  duration_costs?: Record<string, number>
  pricing_quality?: '480p' | '720p'
  images: Array<{ index: number; role: 'reference' | 'first_frame' | 'last_frame'; binding: 'fixed' | 'upload' | 'choice' }>
  videos: Array<{ index: number; role: 'reference'; binding: 'fixed' | 'upload' }>
}

export interface VideoPromptPreset {
  wan3OwnerTaskId?: string
  wan3Recipe?: import('./wan3-prime-api').Wan3PrimeRecipe
  repeatReferenceSlots?: VideoRepeatReferenceSlots

  seedance25IdentityTransfer?: boolean
  seedance25Resolution?: '480p' | '720p'
  title: string
  prompt: string
  model?: string | null
  scenario?: ScenarioType | null
  ratio?: string | null
  duration?: number | null
  sourceFeedGenId?: number | null
  promptHidden?: boolean
  initialStartImage?: UploadedFile[]
  initialPhotoReferences?: UploadedFile[]
  initialVideoReferences?: UploadedFile[]
  repeatUserFields?: TrendUserField[]
}

export interface ImageModel {
  id: string
  label: string
  description: string
  cost: number
  ratios: string[]
  requires_reference: boolean
  max_references: number
  qualities?: string[]
  quality_costs?: Record<string, number>
  reference_unit_cost?: number
  supports_layers?: boolean
  supports_output_format?: boolean
  supports_background?: boolean
  supports_nsfw_checker?: boolean
  supports_nsfw_mode?: boolean
}

export interface VideoModel {
  id: string
  label: string
  description: string
  durations: number[]
  ratios: string[]
  supports: ScenarioType[]
  costs: Record<string, number>
  quality_costs?: Record<string, number>
  quality_duration_costs?: Record<string, Record<string, number>>
  grok_modes?: string[]
  grok_resolutions?: string[]
  veo_generation_types?: string[]
  veo_resolutions?: string[]
  wan_resolutions?: string[]
  happywan_defaults?: HappyWanDefaults
  happywan_public_enabled?: boolean
  supports_translation?: boolean
  supports_seed?: boolean
  supports_watermark?: boolean
  supports_wan_audio?: boolean
  supports_negative_prompt?: boolean
  supports_cfg_scale?: boolean
  supports_nsfw_checker?: boolean
  requires_quality_pricing?: boolean
  omni_modes?: string[]
  omni_resolutions?: string[]
  omni_audio_cost?: number
  omni_character_cost?: number
  omni_base_voices?: string[]
  supports_omni_seed?: boolean
  supports_omni_audio_ids?: boolean
  supports_omni_character_ids?: boolean
  supports_omni_character_audio_ids?: boolean
  max_image_references?: number
  max_video_references?: number
  max_audio_references?: number
}

export interface PaymentPackage {
  id: string
  name: string
  credits: number
  price_rub: number
  price_usd?: number
  price_stars?: number
  lava_offer_id?: string
  lava_currency?: string
  lava_foreign_product_id?: string
  lava_foreign_offer_id?: string
  lava_foreign_currency?: string
  robokassa_enabled?: boolean
  freekassa_enabled?: boolean
  bonus_credits?: number
  popular?: boolean
  description?: string
}

export type PaymentProvider =
  | 'tribute'
  | 'telegram_stars'
  | 'yookassa'
  | 'lava'
  | 'lava_card'
  | 'lava_sbp'
  | 'lava_foreign'
  | 'lava_foreign_card'
  | 'lava_foreign_paypal'
  | 'robokassa'
  | 'freekassa_card'
  | 'freekassa_sbp'

export interface CreatePaymentResponse {
  ok: true
  provider: PaymentProvider
  order_id: string
  payment_id: string
  payment_url: string
  invoice_url?: string
  stars_amount?: number
  credits: number
  promo_bonus_credits?: number
  promo_code?: string
}

export interface Task {
  feed_id?: number | null
  task_id: string
  type: TaskType
  model: string
  model_label: string
  aspect_ratio: string
  status: TaskStatus
  result_url?: string | null
  result_urls?: string[]
  layers_archive_url?: string | null
  created_at: string
  prompt_preview: string
  cost: number
  duration?: number | null
  prompt_hidden?: boolean
  prompt_actions_allowed?: boolean
  is_public_feed?: boolean
  is_profile_visible?: boolean
  publication_scope?: 'private' | 'profile' | 'feed'
  feed_interactions_enabled?: boolean
  is_prompt_library?: boolean
  feed_prompt_visible?: boolean
  feed_references_visible?: boolean
  feed_reference_selection?: {
    images: number[]
    videos: number[]
  } | null
  /** Owner-only permission; omitted or null never authorizes private repeat use. */
  feed_repeat_reference_selection?: {
    images: number[]
    videos?: number[]
  } | null
  allow_downstream_repeat?: boolean
  feed_blurred?: boolean
  is_adult_content?: boolean
}

export interface StudioVideoDownload {
  browser_url: string
  native_url?: string
  file_name?: string
}

export interface TaskDetail extends Task {
  video_download?: StudioVideoDownload
  prompt: string
  publication_reference_images?: string[]
  publication_reference_videos?: string[]
  /** Owner-only defaults for an explicitly confirmed new publication. */
  default_repeat_reference_selection?: { images: number[]; videos?: number[] }
  /** Eligible owner-only choices, independently of the saved selection. */
  selectable_repeat_reference_selection?: { images: number[]; videos?: number[] }
  publication_reference_image_indices?: number[]
  publication_reference_video_indices?: number[]
  repeat_personalization_editor_enabled?: boolean
  repeat_image_choices_supported?: boolean
  repeat_image_slot_indices?: number[]
  repeat_photo_targets?: { index: number; label: string; preview?: string }[]
  repeat_user_fields?: TrendUserField[]
  request_data?: {
    source_reference_images?: string[]
    reference_images?: string[]
    v_reference_videos?: string[]
    audio_reference?: string | null
    [key: string]: unknown
  }
}

export interface BootstrapResponse {
  ok: true
  telegram_id?: number
  first_name: string
  last_name?: string
  telegram_username?: string
  photo_url?: string
  referral_code?: string
  profile_link?: string
  referral_link?: string
  channel_url?: string
  prompt_repeat_balance_rub?: number
  prompt_repeat_total_rub?: number
  bot_username?: string
  support_contact?: string
  telegram_chat_available?: boolean
  telegram_bot_start_required?: boolean
  credits: number
  is_admin: boolean
  astro_facts_enabled?: boolean
  christmas_theme_enabled?: boolean
  mini_app_url: string
  actions?: string[]
  payment_packages?: PaymentPackage[]
  image_models: ImageModel[]
  video_models: VideoModel[]
  recent_tasks: Task[]
  saved_references?: SavedReference[]
}

export interface TrendUserField {
  key: string
  label: string
  /** Admin-only matching text inside the private source prompt; removed from public API. */
  original_value?: string
  type: 'text' | 'number' | 'date'
  required?: boolean
  placeholder?: string
  min?: number
  max?: number
  max_length?: number
  suffix?: string
  /** Optional author-curated values shown as one-tap choices in admin preview. */
  choices?: string[]
  image_choices?: { id: string; label: string; image_url: string }[]
  /** Optional position of the original image to replace with a curated choice. */
  image_slot_index?: number
  allow_custom_image?: boolean
}

export interface TrendGenerationSettings {
  happywan_repeat_fields?: TrendUserField[]
  generic_photo_choice_fields?: TrendUserField[]
  generic_photo_reference_count?: number
  generic_photo_choices_version?: 1
  model_edit_version?: number
  kind: 'image' | 'video'
  // Manual WAN recipes supply their own input roles and aspect ratio.
  user_input?: 'photo'
  model: string
  ratio?: string
  /** Safe dispatch marker; never includes the private recipe or model. */
  wan3_recipe_version?: 1
  happywan_recipe?: true
  wan3_recipe?: WanTrendRecipe
  wan3_replacement_keys?: string[]
  wan3_reference_labels?: Record<string, string>
  preview_type?: 'image' | 'video'
  reference_count?: number
  reference_labels?: string[]
  reference_slots?: TrendReferenceSlot[]
  automatic_hidden_references?: boolean
  required_video_duration_seconds?: number
  user_fields?: TrendUserField[]
  quality?: string
  count?: number
  nsfw_checker?: boolean
  nsfw_enabled?: boolean
  scenario?: ScenarioType
  duration?: number
  grok_mode?: string
  grok_resolution?: string
  veo_generation_type?: string
  veo_translation?: boolean
  veo_resolution?: string
  veo_seed?: number | null
  veo_watermark?: string
  kling_negative_prompt?: string
  kling_cfg_scale?: number
  omni_resolution?: string
  omni_seed?: number | null
  omni_audio_ids?: string[]
  omni_character_ids?: string[]
  omni_base_voice?: string
  omni_voice_name?: string
  omni_voice_description?: string
  omni_example_dialogue?: string
  omni_character_name?: string
  omni_character_audio_ids?: string[]
  genjutsu_recipe_id?: string
}

export interface TrendReferenceSlot {
  media_type: 'image' | 'video' | 'audio'
  position: number
  label: string
  image_choices?: TrendUserField['image_choices']
  allow_custom_image?: boolean
}

export interface PromptItem {
  id: number
  title: string
  description: string
  prompt_text: string
  category: 'art' | 'business' | 'marketing' | 'photo' | 'video' | 'other'
  tags: string[]
  // Omitted for non-admin viewers of curated trends.
  uses_count?: number
  /** Admin-only completed, uniquely task-linked repetitions (not accepted launches). */
  successful_runs_count?: number | null
  likes: number
  repeat_cost?: number | null
  /** WAN catalog-only lower bound/reserve, not the final quote or debit. */
  repeat_price_hint?: { amount: number; kind: 'from' | 'reserve' } | null
  preview_url?: string | null
  preview_poster_url?: string | null
  model?: string | null
  generation_settings?: TrendGenerationSettings | null
  author_id: number
  status: 'pending' | 'approved' | 'rejected' | 'deactivated'
  reject_reason?: string | null
  ai_moderation_decision?: string | null
  created_at?: string | null
}

export interface FeedItem {
  /** URL-free replacement contract for explicitly authorized foreign video repeats. */
  repeat_reference_slots?: VideoRepeatReferenceSlots
  /** Admin-preview labels only; source prompt bindings never appear on feed cards. */
  repeat_user_fields?: TrendUserField[]

  genjutsu_recipe_id?: string | null
  id: number
  task_id: string
  model: string
  gen_type: 'image' | 'video'
  img_quality?: string | null
  result_url: string
  preview_url?: string | null
  result_urls: string[]
  publication_link?: string | null
  repeat_share_url?: string | null
  telegram_post_share_url?: string | null
  media_unavailable?: boolean
  prompt?: string | null
  likes_count: number
  shares_count: number
  comments_count?: number
  aspect_ratio: string
  duration?: number | null
  scenario?: ScenarioType | null
  reference_images?: string[]
  reference_videos?: string[]
  reference_permission?: "granted" | "not_granted" | "replaceable" | "no_references" | "unavailable"
  references_count?: number
  image_repeat_source_slot_count?: number
  canonical_image_repeat?: boolean
  canonical_video_repeat?: boolean
  image_repeat_unavailable_reason?: string
  references_hidden?: boolean
  author: string
  author_referral_code?: string | null
  author_photo_url?: string | null
  is_mine: boolean
  is_profile_visible?: boolean
  publication_scope?: 'private' | 'profile' | 'feed'
  feed_interactions_enabled?: boolean
  can_remove?: boolean
  can_blur?: boolean
  remixes: number
  score: number
  created_at: string
  prompt_hidden?: boolean
  prompt_actions_allowed?: boolean
  feed_prompt_visible?: boolean
  feed_references_visible?: boolean
  feed_blurred?: boolean
  is_adult_content?: boolean
}

export interface FeedDeepLink {
  item: FeedItem
  action: 'preview' | 'remix'
}

export interface FeedComment {
  // Legacy Telegram comment or actor-neutral VK comment (vk:<id>).
  id: number | string
  gen_id: number
  text: string
  author: string
  author_referral_code?: string | null
  is_mine: boolean
  created_at: string
}

export interface AppState {
  mode: AppMode
  christmasThemeEnabled?: boolean
  isLoading: boolean
  error: string | null
  user: {
    telegramId?: number
    firstName: string
    lastName?: string
    username?: string
    photoUrl?: string
    referralCode?: string
    profileLink?: string
    referralLink?: string
    channelUrl?: string
    promptRepeatBalanceRub?: number
    promptRepeatTotalRub?: number
    botUsername?: string
    supportContact?: string
    telegramChatAvailable: boolean
    telegramBotStartRequired: boolean
    credits: number
    isAdmin: boolean
    astroFactsEnabled?: boolean
  }
  imageModels: ImageModel[]
  videoModels: VideoModel[]
  recentTasks: Task[]
  savedReferences: UploadedFile[]
  paymentPackages: PaymentPackage[]
  lastSync: Date | null
}

export interface ProfileSummary {
  referral_code: string
  first_name?: string
  last_name?: string
  username?: string
  display_name: string
  photo_url?: string | null
  profile_link?: string
  referral_link?: string
  channel_url?: string
  posts_count?: number
  likes_count?: number
  shares_count?: number
  remixes_count?: number
  is_me: boolean
}

export interface SavedReference {
  id: string
  kind: UploadedFileType
  url: string
  filename: string
  content_type?: string
  source?: string
  created_at?: string | null
  last_used_at?: string | null
}

export interface UploadedFile {
  id: string
  name: string
  url: string
  preview_url?: string
  type: UploadedFileType
  size: number
  uploading?: boolean
  saved_reference_id?: string | null
  created_at?: string | null
  source?: string
}
