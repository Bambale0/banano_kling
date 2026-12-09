import { isHiddenImageModel } from './hidden-image-models'

test('hides both Nano Banana 3 route spellings without hiding existing models', () => {
  expect(isHiddenImageModel('banana_3')).toBe(true)
  expect(isHiddenImageModel('nano-banana-3')).toBe(true)
  for (const model of ['banana_2', 'banana_pro', 'happywan', undefined]) {
    expect(isHiddenImageModel(model)).toBe(false)
  }
})
