'use client'

import { TrendPhotoChoiceEditor, trendPhotoChoicesValid } from '@/components/trend-photo-choice-editor'
import type { ComponentProps } from 'react'

// Keep the previous entry point for callers outside the trends tab.
export const seedanceChoicesValid = trendPhotoChoicesValid
export function SeedanceTrendChoiceEditor(props: Omit<ComponentProps<typeof TrendPhotoChoiceEditor>, 'modelLabel' | 'keyPrefix'>) {
  return <TrendPhotoChoiceEditor {...props} modelLabel="Seedance" keyPrefix="seedance_photo_" />
}
