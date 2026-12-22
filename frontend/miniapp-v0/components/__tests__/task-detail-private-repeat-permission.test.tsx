import '@testing-library/jest-dom'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'

import { TaskDetailPanel } from '@/components/task-detail-panel'
import { publishGeneration, unpublishGeneration } from '@/lib/api'
import { useApp } from '@/lib/app-context'
import type { FeedItem, TaskDetail } from '@/lib/types'

jest.mock('@/lib/api', () => ({
  publishGeneration: jest.fn(),
  removeGenerationPrompt: jest.fn(),
  saveGenerationPrompt: jest.fn(),
  unpublishGeneration: jest.fn(),
}))
jest.mock('@/lib/app-context', () => ({ useApp: jest.fn() }))
jest.mock('@/lib/feed-events', () => ({ notifyFeedChanged: jest.fn() }))
jest.mock('@/components/seedance-trend-publisher', () => ({ SeedanceTrendPublisher: () => null }))

const mockedUseApp = useApp as jest.MockedFunction<typeof useApp>
const mockedPublish = publishGeneration as jest.MockedFunction<typeof publishGeneration>
const mockedUnpublish = unpublishGeneration as jest.MockedFunction<typeof unpublishGeneration>
const updateTask = jest.fn()

function imageTask(overrides: Partial<TaskDetail> = {}): TaskDetail {
  return {
    task_id: 'image-task',
    type: 'image',
    model: 'banana_pro',
    model_label: 'Nano Banana Pro',
    aspect_ratio: '1:1',
    status: 'completed',
    result_url: 'https://example.test/result.jpg',
    created_at: '2026-10-03T00:00:00Z',
    prompt_preview: 'portrait',
    prompt: 'portrait',
    cost: 1,
    publication_reference_images: [
      'https://example.test/face.jpg',
      'https://example.test/outfit.jpg',
    ],
    publication_reference_image_indices: [1, 4],
    ...overrides,
  }
}

function videoTask(overrides: Partial<TaskDetail> = {}): TaskDetail {
  return {
    task_id: 'video-task',
    type: 'video',
    model: 'seedance_2_5',
    model_label: 'Seedance 2.5',
    aspect_ratio: '9:16',
    duration: 10,
    status: 'completed',
    result_url: 'https://example.test/result.mp4',
    created_at: '2026-10-08T00:00:00Z',
    prompt_preview: 'video',
    prompt: 'video',
    cost: 10,
    publication_reference_images: [
      'https://example.test/person.jpg',
    ],
    publication_reference_videos: [
      'https://example.test/motion.mp4',
    ],
    publication_reference_image_indices: [2],
    publication_reference_video_indices: [5],
    ...overrides,
  }
}

function useTask(taskDetail: TaskDetail, isTaskDetailOpen = true) {
  mockedUseApp.mockReturnValue({
    state: { user: { isAdmin: false } },
    taskDetail,
    isTaskDetailOpen,
    closeTaskDetail: jest.fn(),
    updateTask,
  } as unknown as ReturnType<typeof useApp>)
}

function openPublicationEditor() {
  fireEvent.click(screen.getByRole('button', { name: /^(Опубликовать|Настроить публикацию)$/ }))
}

function savePublication() {
  fireEvent.click(screen.getAllByRole('button', { name: /^(Опубликовать|Сохранить публикацию)$/ })[0])
}

describe('TaskDetailPanel private image-repeat permission', () => {
  beforeEach(() => {
    jest.clearAllMocks()
    mockedUnpublish.mockReset().mockResolvedValue(undefined)
    jest.spyOn(window, 'confirm').mockReturnValue(true)
    mockedPublish.mockReset().mockResolvedValue({
      task_id: 'image-task',
      publication_scope: 'feed',
      feed_references_visible: false,
      feed_interactions_enabled: true,
    } as FeedItem)
    useTask(imageTask())
  })

  afterEach(() => jest.restoreAllMocks())

  it('publishes the recommended slots without a separate permission selector or copy', async () => {
    useTask(imageTask({ default_repeat_reference_selection: { images: [1, 4] } } as Partial<TaskDetail>))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    expect(screen.queryByRole('group', { name: 'Референсы для повторов' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Выбранные оригиналы/)).not.toBeInTheDocument()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      repeatReferenceImageIndices: [1, 4], referencesVisible: false,
    })))
  })


  it('uses the owner-only photo and video defaults without exposing a selector', async () => {
    useTask(videoTask({ default_repeat_reference_selection: { images: [2], videos: [5] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    expect(screen.queryByRole('checkbox', { name: /для повторов/ })).not.toBeInTheDocument()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('video-task', expect.objectContaining({
      referencesVisible: false, repeatReferenceImageIndices: [2], repeatReferenceVideoIndices: [5],
    })))
  })

  it('keeps the existing private selection unchanged when editing a publication', async () => {
    useTask(imageTask({
      is_public_feed: true, is_profile_visible: true,
      feed_repeat_reference_selection: { images: [4] },
      default_repeat_reference_selection: { images: [1, 4] },
    }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      referencesVisible: false, repeatReferenceImageIndices: [4],
    })))
  })

  it('does not infer legacy consent from visible photos or widen saved permissions', async () => {
    useTask(imageTask({ is_profile_visible: true, feed_references_visible: true,
      feed_reference_selection: { images: [1, 4], videos: [] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      referencesVisible: true, referenceImageIndices: [1, 4], repeatReferenceImageIndices: [],
    })))
  })

  it('never shifts an unavailable source index to a different photo', async () => {
    useTask(imageTask({ is_profile_visible: true, feed_repeat_reference_selection: { images: [0, 4] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      repeatReferenceImageIndices: [4],
    })))
  })

  it('respects grant revocation during refresh while the publication editor is open', async () => {
    const task = imageTask({ is_profile_visible: true, feed_repeat_reference_selection: { images: [1, 4] } })
    useTask(task)
    const view = render(<TaskDetailPanel />)
    openPublicationEditor()
    useTask({ ...task, feed_repeat_reference_selection: { images: [4] } })
    view.rerender(<TaskDetailPanel />)
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      repeatReferenceImageIndices: [4],
    })))
  })

  it('does not add newly arriving media to a draft or shift absent files', async () => {
    useTask(imageTask({ default_repeat_reference_selection: { images: [1] },
      publication_reference_images: ['https://example.test/face.jpg'], publication_reference_image_indices: [1] }))
    const view = render(<TaskDetailPanel />)
    openPublicationEditor()
    useTask(imageTask({ default_repeat_reference_selection: { images: [1, 4] } }))
    view.rerender(<TaskDetailPanel />)
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      repeatReferenceImageIndices: [1],
    })))
  })

  it('keeps visibility and replacement permissions independent', async () => {
    useTask(imageTask({ default_repeat_reference_selection: { images: [1, 4] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Рефы (2)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Исключить фото-референс 1' }))
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      referencesVisible: true, referenceImageIndices: [4], repeatReferenceImageIndices: [1, 4],
    })))
  })

  it('does not publish after cancelled confirmation', () => {
    jest.spyOn(window, 'confirm').mockReturnValue(false)
    useTask(imageTask({ default_repeat_reference_selection: { images: [1, 4] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    savePublication()
    expect(mockedPublish).not.toHaveBeenCalled()
    expect(updateTask).not.toHaveBeenCalled()
  })

  it('retains the effective selection after a failed save and retries once', async () => {
    mockedPublish.mockRejectedValueOnce(new Error('Network error'))
    useTask(imageTask({ default_repeat_reference_selection: { images: [4] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    savePublication()
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^Опубликовать$/ })[0]).toBeEnabled())
    expect(updateTask).not.toHaveBeenCalled()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenNthCalledWith(2, 'image-task', expect.objectContaining({
      repeatReferenceImageIndices: [4],
    })))
  })

  it('prevents duplicate submissions while saving', async () => {
    let finish: ((result: FeedItem) => void) | undefined
    mockedPublish.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    useTask(imageTask({ default_repeat_reference_selection: { images: [4] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    savePublication()
    expect(screen.getAllByRole('button', { name: /^Опубликовать$/ })[0]).toBeDisabled()
    savePublication()
    expect(mockedPublish).toHaveBeenCalledTimes(1)
    finish?.({ publication_scope: 'feed' } as FeedItem)
    await waitFor(() => expect(updateTask).toHaveBeenCalledTimes(1))
  })

  it('does not display status or implicitly select unavailable references', async () => {
    useTask(imageTask({ publication_reference_images: [], publication_reference_image_indices: [],
      default_repeat_reference_selection: { images: [4] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    expect(screen.queryByText(/это не означает отказ автора/i)).not.toBeInTheDocument()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      repeatReferenceImageIndices: [],
    })))
  })

  it('clears saved grants on unpublish', async () => {
    useTask(imageTask({ is_public_feed: true, feed_repeat_reference_selection: { images: [4] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Убрать публикацию' }))
    await waitFor(() => expect(updateTask).toHaveBeenCalledWith('image-task', expect.objectContaining({
      is_public_feed: false, feed_repeat_reference_selection: { images: [] },
    })))
  })

  it('does not mutate the existing grant if unpublish fails', async () => {
    mockedUnpublish.mockRejectedValueOnce(new Error('Network error'))
    useTask(imageTask({ is_profile_visible: true, feed_repeat_reference_selection: { images: [4] } }))
    render(<TaskDetailPanel />)
    openPublicationEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Убрать публикацию' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Убрать публикацию' })).toBeEnabled())
    expect(updateTask).not.toHaveBeenCalled()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      repeatReferenceImageIndices: [4],
    })))
  })

  it('resets defaults when switching tasks', async () => {
    useTask(videoTask({ default_repeat_reference_selection: { images: [2], videos: [5] } }))
    const view = render(<TaskDetailPanel />)
    openPublicationEditor()
    useTask(imageTask({ task_id: 'another-image', default_repeat_reference_selection: { images: [4] } }))
    view.rerender(<TaskDetailPanel />)
    openPublicationEditor()
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('another-image', expect.objectContaining({
      repeatReferenceImageIndices: [4],
    })))
  })

  it('keeps the other open editor fields across an equivalent refresh', async () => {
    const task = imageTask({ default_repeat_reference_selection: { images: [4] } })
    useTask(task)
    const view = render(<TaskDetailPanel />)
    openPublicationEditor()
    fireEvent.click(screen.getByRole('button', { name: 'Описание' }))
    fireEvent.click(screen.getByRole('button', { name: 'Рефы (2)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Исключить фото-референс 1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Blur' }))
    fireEvent.click(screen.getByRole('button', { name: 'Только профиль' }))
    useTask(JSON.parse(JSON.stringify(task)) as TaskDetail)
    view.rerender(<TaskDetailPanel />)
    savePublication()
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledWith('image-task', expect.objectContaining({
      promptVisible: true, referencesVisible: true, referenceImageIndices: [4],
      repeatReferenceImageIndices: [4], blurred: true, publicationScope: 'profile',
    })))
    expect(mockedPublish.mock.calls[0][1]).not.toHaveProperty('allowDownstreamRepeat')
  })
})
