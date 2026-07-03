/**
 * Built-in desktop themes. Names match the CLI skins / dashboard presets.
 * Add new themes here — no code changes needed elsewhere.
 */

import type { DesktopTheme, DesktopThemeTypography } from './types'

// Color-emoji fonts to append to every stack as a last resort. None of the UI
// text/mono fonts carry emoji glyphs, so without this emoji render as tofu
// boxes on platforms whose default text font lacks them (e.g. Linux/#40364).
// Covers macOS, Windows, Linux, plus the `emoji` generic for anything else.
export const EMOJI_FALLBACK =
  '"Apple Color Emoji", "Segoe UI Emoji", "Segoe UI Symbol", "Noto Color Emoji", emoji'

const SYSTEM_SANS =
  '"Segoe WPC", "Segoe UI", -apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", system-ui, sans-serif, ' +
  EMOJI_FALLBACK

const SYSTEM_MONO =
  '"Cascadia Code", "JetBrains Mono", "SF Mono", ui-monospace, Menlo, Monaco, Consolas, monospace, ' + EMOJI_FALLBACK

export const DEFAULT_TYPOGRAPHY: DesktopThemeTypography = { fontSans: SYSTEM_SANS, fontMono: SYSTEM_MONO }

const NOUS_BLUE = '#0053FD'
const PSYCHE_BLUE = '#1540B1'
const PSYCHE_WARM = '#FFE6CB'

const nousTint = (pct: number) => `color-mix(in srgb, ${NOUS_BLUE} ${pct}%, #FFFFFF)`
const nousTintTransparent = (pct: number) => `color-mix(in srgb, ${NOUS_BLUE} ${pct}%, transparent)`

/**
 * Nous — canonical Hermes desktop identity. The palette keeps the current
 * glass geometry neutral, then lets the old bb/gui blue and psyche cream
 * return as accent seeds.
 */
export const nousTheme: DesktopTheme = {
  name: 'nous',
  label: 'Nous',
  description: 'Glass neutrals with Nous blue accents',
  colors: {
    background: '#F8FAFF',
    foreground: '#17171A',
    card: '#FFFFFF',
    cardForeground: '#17171A',
    muted: nousTint(5),
    mutedForeground: '#666678',
    popover: '#FFFFFF',
    popoverForeground: '#17171A',
    primary: NOUS_BLUE,
    primaryForeground: '#FCFCFC',
    secondary: nousTint(7),
    secondaryForeground: '#242432',
    accent: nousTint(10),
    accentForeground: '#202030',
    border: nousTintTransparent(22),
    input: nousTintTransparent(30),
    ring: NOUS_BLUE,
    midground: NOUS_BLUE,
    composerRing: NOUS_BLUE,
    destructive: '#C72E4D',
    destructiveForeground: '#FFFFFF',
    sidebarBackground: '#F3F7FF',
    sidebarBorder: nousTintTransparent(18),
    userBubble: nousTint(6),
    userBubbleBorder: nousTintTransparent(24)
  },
  darkColors: {
    background: '#0D2F86',
    foreground: PSYCHE_WARM,
    card: '#12378F',
    cardForeground: PSYCHE_WARM,
    muted: '#183F9A',
    mutedForeground: '#B5C7F3',
    popover: '#123A96',
    popoverForeground: PSYCHE_WARM,
    primary: PSYCHE_WARM,
    primaryForeground: '#0D2F86',
    secondary: '#1B45A4',
    secondaryForeground: '#E0E8FF',
    accent: PSYCHE_BLUE,
    accentForeground: '#F0F4FF',
    border: '#3158AD',
    input: '#0B2566',
    ring: PSYCHE_WARM,
    midground: NOUS_BLUE,
    composerRing: PSYCHE_WARM,
    destructive: '#C0473A',
    destructiveForeground: '#FEF2F2',
    sidebarBackground: '#09286F',
    sidebarBorder: '#234A9C',
    userBubble: '#143B91',
    userBubbleBorder: '#3A63BD'
  },
  typography: {
    fontSans: SYSTEM_SANS,
    fontMono: `"Courier Prime", ${SYSTEM_MONO}`,
    fontUrl: 'https://fonts.googleapis.com/css2?family=Courier+Prime:wght@400;700&display=swap'
  }
}

/** Deep blue-violet with cool accents. Matches the dashboard midnight theme. */
export const midnightTheme: DesktopTheme = {
  name: 'midnight',
  label: 'Midnight',
  description: 'Deep blue-violet with cool accents',
  colors: {
    background: '#08081c',
    foreground: '#ddd6ff',
    card: '#0d0d28',
    cardForeground: '#ddd6ff',
    muted: '#13133a',
    mutedForeground: '#7c7ab0',
    popover: '#0f0f2e',
    popoverForeground: '#ddd6ff',
    primary: '#ddd6ff',
    primaryForeground: '#08081c',
    secondary: '#1a1a4a',
    secondaryForeground: '#c4bff0',
    accent: '#1a1a44',
    accentForeground: '#d0c8ff',
    border: '#1e1e52',
    input: '#1e1e52',
    ring: '#8b80e8',
    midground: '#8b80e8',
    destructive: '#b03060',
    destructiveForeground: '#fef2f2',
    sidebarBackground: '#06061a',
    sidebarBorder: '#12123a',
    userBubble: '#14143a',
    userBubbleBorder: '#242466'
  },
  typography: {
    fontMono: `"JetBrains Mono", ${SYSTEM_MONO}`,
    fontUrl: 'https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&display=swap'
  }
}

/** Warm crimson and bronze — forge vibes. Matches the CLI ares skin. */
export const emberTheme: DesktopTheme = {
  name: 'ember',
  label: 'Ember',
  description: 'Warm crimson and bronze — forge vibes',
  colors: {
    background: '#160800',
    foreground: '#ffd8b0',
    card: '#1e0e04',
    cardForeground: '#ffd8b0',
    muted: '#2a1408',
    mutedForeground: '#aa7a56',
    popover: '#221008',
    popoverForeground: '#ffd8b0',
    primary: '#ffd8b0',
    primaryForeground: '#160800',
    secondary: '#341800',
    secondaryForeground: '#f0c090',
    accent: '#301600',
    accentForeground: '#e8c080',
    border: '#3a1c08',
    input: '#3a1c08',
    ring: '#d97316',
    midground: '#d97316',
    destructive: '#c43010',
    destructiveForeground: '#fef2f2',
    sidebarBackground: '#100600',
    sidebarBorder: '#2a1004',
    userBubble: '#2a1000',
    userBubbleBorder: '#4a2010'
  },
  typography: {
    fontMono: `"IBM Plex Mono", ${SYSTEM_MONO}`,
    fontUrl: 'https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;700&display=swap'
  }
}

/** Clean grayscale. Matches the CLI mono skin and dashboard mono theme. */
export const monoTheme: DesktopTheme = {
  name: 'mono',
  label: 'Mono',
  description: 'Clean grayscale — minimal and focused',
  colors: {
    background: '#0e0e0e',
    foreground: '#eaeaea',
    card: '#141414',
    cardForeground: '#eaeaea',
    muted: '#1e1e1e',
    mutedForeground: '#808080',
    popover: '#181818',
    popoverForeground: '#eaeaea',
    primary: '#eaeaea',
    primaryForeground: '#0e0e0e',
    secondary: '#262626',
    secondaryForeground: '#c8c8c8',
    accent: '#222222',
    accentForeground: '#d8d8d8',
    border: '#2a2a2a',
    input: '#2a2a2a',
    ring: '#9a9a9a',
    midground: '#9a9a9a',
    destructive: '#a84040',
    destructiveForeground: '#fef2f2',
    sidebarBackground: '#0a0a0a',
    sidebarBorder: '#202020',
    userBubble: '#1a1a1a',
    userBubbleBorder: '#363636'
  }
}

/** Neon green on black. Matches the CLI cyberpunk skin and dashboard theme. */
export const cyberpunkTheme: DesktopTheme = {
  name: 'cyberpunk',
  label: 'Cyberpunk',
  description: 'Neon green on black — matrix terminal',
  colors: {
    background: '#000a00',
    foreground: '#00ff41',
    card: '#001200',
    cardForeground: '#00ff41',
    muted: '#001a00',
    mutedForeground: '#1a8a30',
    popover: '#001000',
    popoverForeground: '#00ff41',
    primary: '#00ff41',
    primaryForeground: '#000a00',
    secondary: '#002800',
    secondaryForeground: '#00cc34',
    accent: '#002000',
    accentForeground: '#00e038',
    border: '#003000',
    input: '#003000',
    ring: '#00ff41',
    midground: '#00ff41',
    destructive: '#ff003c',
    destructiveForeground: '#000a00',
    sidebarBackground: '#000600',
    sidebarBorder: '#001800',
    userBubble: '#001400',
    userBubbleBorder: '#004800'
  },
  typography: {
    fontMono: `"Courier New", Courier, monospace, ${EMOJI_FALLBACK}`,
    fontSans: `"Courier New", Courier, monospace, ${EMOJI_FALLBACK}`
  }
}

/** Cool slate blue for developers. Matches the CLI slate skin. */
export const slateTheme: DesktopTheme = {
  name: 'slate',
  label: 'Slate',
  description: 'Cool slate blue — focused developer theme',
  colors: {
    background: '#0d1117',
    foreground: '#c9d1d9',
    card: '#161b22',
    cardForeground: '#c9d1d9',
    muted: '#21262d',
    mutedForeground: '#8b949e',
    popover: '#1c2128',
    popoverForeground: '#c9d1d9',
    primary: '#c9d1d9',
    primaryForeground: '#0d1117',
    secondary: '#2a3038',
    secondaryForeground: '#adb5bf',
    accent: '#1e2530',
    accentForeground: '#c0c8d0',
    border: '#30363d',
    input: '#30363d',
    ring: '#58a6ff',
    midground: '#58a6ff',
    destructive: '#cf4848',
    destructiveForeground: '#fef2f2',
    sidebarBackground: '#090d13',
    sidebarBorder: '#1c2228',
    userBubble: '#1e2a38',
    userBubbleBorder: '#2e4060'
  },
  typography: {
    fontMono: `"JetBrains Mono", ${SYSTEM_MONO}`
  }
}

// Ok Agent 品牌主题——沉稳祖母绿（"Say Ok, get it done"，绿=确认/搞定）。
// 绿度比 WorkBuddy 更沉、偏祖母绿/松石，商务感而非鲜亮 lime，避开撞色。
const OK_GREEN = '#0E9F6E'
const okTint = (pct: number) => `color-mix(in srgb, ${OK_GREEN} ${pct}%, #FFFFFF)`
const okTintTransparent = (pct: number) => `color-mix(in srgb, ${OK_GREEN} ${pct}%, transparent)`

export const okGreenTheme: DesktopTheme = {
  name: 'okgreen',
  label: 'Ok 绿',
  description: '沉稳祖母绿——Ok Agent 品牌色（Say Ok, get it done）',
  colors: {
    background: '#F7FBF9',
    foreground: '#16201B',
    card: '#FFFFFF',
    cardForeground: '#16201B',
    muted: okTint(5),
    mutedForeground: '#5C6B63',
    popover: '#FFFFFF',
    popoverForeground: '#16201B',
    primary: OK_GREEN,
    primaryForeground: '#FCFCFC',
    secondary: okTint(7),
    secondaryForeground: '#1F2B25',
    accent: okTint(10),
    accentForeground: '#1B2620',
    border: okTintTransparent(22),
    input: okTintTransparent(30),
    ring: OK_GREEN,
    midground: OK_GREEN,
    composerRing: OK_GREEN,
    destructive: '#C72E4D',
    destructiveForeground: '#FFFFFF',
    sidebarBackground: '#F1F8F4',
    sidebarBorder: okTintTransparent(18),
    userBubble: okTint(6),
    userBubbleBorder: okTintTransparent(24)
  },
  darkColors: {
    background: '#0E1411',
    foreground: '#E7ECE9',
    card: '#141B17',
    cardForeground: '#E7ECE9',
    muted: '#1A221D',
    mutedForeground: '#9BB0A5',
    popover: '#141B17',
    popoverForeground: '#E7ECE9',
    primary: '#34D399',
    primaryForeground: '#08130D',
    secondary: '#1E2722',
    secondaryForeground: '#DDE8E2',
    accent: '#1B4D3A',
    accentForeground: '#E6F4EC',
    border: '#2A382F',
    input: '#0B120E',
    ring: '#34D399',
    midground: '#34D399',
    composerRing: '#34D399',
    destructive: '#D9685A',
    destructiveForeground: '#FEF2F2',
    sidebarBackground: '#0B120F',
    sidebarBorder: '#243029',
    userBubble: '#15201A',
    userBubbleBorder: '#2E3F35'
  },
  typography: DEFAULT_TYPOGRAPHY
}

// 信赖蓝——企业稳妥的科技/可靠色。比内置 Nous/Midnight 更亮、更"日间办公"。
const TRUST_BLUE = '#2563EB'
const blueTint = (pct: number) => `color-mix(in srgb, ${TRUST_BLUE} ${pct}%, #FFFFFF)`
const blueTintTransparent = (pct: number) => `color-mix(in srgb, ${TRUST_BLUE} ${pct}%, transparent)`

export const trustBlueTheme: DesktopTheme = {
  name: 'trustblue',
  label: '信赖蓝',
  description: '企业稳妥的信赖蓝——可靠、专业、不出错',
  colors: {
    background: '#F8FAFF',
    foreground: '#0F172A',
    card: '#FFFFFF',
    cardForeground: '#0F172A',
    muted: blueTint(5),
    mutedForeground: '#5B6577',
    popover: '#FFFFFF',
    popoverForeground: '#0F172A',
    primary: TRUST_BLUE,
    primaryForeground: '#FCFCFC',
    secondary: blueTint(7),
    secondaryForeground: '#1E293B',
    accent: blueTint(10),
    accentForeground: '#1E293B',
    border: blueTintTransparent(22),
    input: blueTintTransparent(30),
    ring: TRUST_BLUE,
    midground: TRUST_BLUE,
    composerRing: TRUST_BLUE,
    destructive: '#C72E4D',
    destructiveForeground: '#FFFFFF',
    sidebarBackground: '#F1F5FF',
    sidebarBorder: blueTintTransparent(18),
    userBubble: blueTint(6),
    userBubbleBorder: blueTintTransparent(24)
  },
  darkColors: {
    background: '#0D1320',
    foreground: '#E6ECF5',
    card: '#131B2B',
    cardForeground: '#E6ECF5',
    muted: '#1A2435',
    mutedForeground: '#9AA8BF',
    popover: '#131B2B',
    popoverForeground: '#E6ECF5',
    primary: '#5B8DEF',
    primaryForeground: '#091020',
    secondary: '#1E2A3D',
    secondaryForeground: '#DCE6F5',
    accent: '#1E3A6B',
    accentForeground: '#E8F0FF',
    border: '#2A3850',
    input: '#0A1020',
    ring: '#5B8DEF',
    midground: '#5B8DEF',
    composerRing: '#5B8DEF',
    destructive: '#D9685A',
    destructiveForeground: '#FEF2F2',
    sidebarBackground: '#0A1018',
    sidebarBorder: '#243149',
    userBubble: '#141E30',
    userBubbleBorder: '#2C3C56'
  },
  typography: DEFAULT_TYPOGRAPHY
}

// 墨韵——低饱和中性 + 黛青，中式克制高级感，最贴中国企业、不撞 WorkBuddy。
export const inkTheme: DesktopTheme = {
  name: 'ink',
  label: '墨韵',
  description: '宣纸暖白与黛青——中式克制、沉稳高级',
  colors: {
    background: '#F5F4F1',
    foreground: '#1A1A1A',
    card: '#FBFAF7',
    cardForeground: '#1A1A1A',
    muted: '#ECEAE4',
    mutedForeground: '#6B6862',
    popover: '#FBFAF7',
    popoverForeground: '#1A1A1A',
    primary: '#3F5E5A',
    primaryForeground: '#F7F7F4',
    secondary: '#E8E6E0',
    secondaryForeground: '#2A2A28',
    accent: '#E0E4E2',
    accentForeground: '#28302E',
    border: 'color-mix(in srgb, #1A1A1A 12%, transparent)',
    input: 'color-mix(in srgb, #1A1A1A 18%, transparent)',
    ring: '#3F5E5A',
    midground: '#3F5E5A',
    composerRing: '#3F5E5A',
    destructive: '#B23A2E',
    destructiveForeground: '#FFFFFF',
    sidebarBackground: '#EFEDE7',
    sidebarBorder: 'color-mix(in srgb, #1A1A1A 10%, transparent)',
    userBubble: '#ECEAE3',
    userBubbleBorder: 'color-mix(in srgb, #1A1A1A 14%, transparent)'
  },
  darkColors: {
    background: '#15161A',
    foreground: '#E4E2DB',
    card: '#1C1D22',
    cardForeground: '#E4E2DB',
    muted: '#22232A',
    mutedForeground: '#9A9890',
    popover: '#1C1D22',
    popoverForeground: '#E4E2DB',
    primary: '#6E9690',
    primaryForeground: '#101512',
    secondary: '#262830',
    secondaryForeground: '#DAD8D0',
    accent: '#2A3A37',
    accentForeground: '#E4EFEB',
    border: '#2E2F36',
    input: '#101116',
    ring: '#6E9690',
    midground: '#6E9690',
    composerRing: '#6E9690',
    destructive: '#CC5B4C',
    destructiveForeground: '#FEF2F2',
    sidebarBackground: '#111216',
    sidebarBorder: '#2A2B32',
    userBubble: '#1A1B20',
    userBubbleBorder: '#33343C'
  },
  typography: DEFAULT_TYPOGRAPHY
}

// 暖石——暖米/暖炭 + 赤陶橙，亲和如可靠同事。和 Ember 同暖系但更"石质/中性"。
export const warmStoneTheme: DesktopTheme = {
  name: 'warmstone',
  label: '暖石',
  description: '暖米与赤陶——温暖亲和、办公耐看',
  colors: {
    background: '#FAF9F7',
    foreground: '#26211D',
    card: '#FFFFFF',
    cardForeground: '#26211D',
    muted: '#F0EDE8',
    mutedForeground: '#6E665E',
    popover: '#FFFFFF',
    popoverForeground: '#26211D',
    primary: '#C2540C',
    primaryForeground: '#FFF8F3',
    secondary: '#EFE9E2',
    secondaryForeground: '#332C26',
    accent: '#F3E7DC',
    accentForeground: '#3A2E24',
    border: 'color-mix(in srgb, #26211D 12%, transparent)',
    input: 'color-mix(in srgb, #26211D 18%, transparent)',
    ring: '#C2540C',
    midground: '#C2540C',
    composerRing: '#C2540C',
    destructive: '#C72E4D',
    destructiveForeground: '#FFFFFF',
    sidebarBackground: '#F4F1EC',
    sidebarBorder: 'color-mix(in srgb, #26211D 10%, transparent)',
    userBubble: '#F1EBE3',
    userBubbleBorder: 'color-mix(in srgb, #26211D 14%, transparent)'
  },
  darkColors: {
    background: '#161310',
    foreground: '#ECE6DE',
    card: '#1E1A16',
    cardForeground: '#ECE6DE',
    muted: '#26211C',
    mutedForeground: '#A89E92',
    popover: '#1E1A16',
    popoverForeground: '#ECE6DE',
    primary: '#E8843F',
    primaryForeground: '#1A0F07',
    secondary: '#2A241E',
    secondaryForeground: '#E5DDD2',
    accent: '#3E2A18',
    accentForeground: '#F6E7D8',
    border: '#352D25',
    input: '#120F0C',
    ring: '#E8843F',
    midground: '#E8843F',
    composerRing: '#E8843F',
    destructive: '#D9685A',
    destructiveForeground: '#FEF2F2',
    sidebarBackground: '#120F0C',
    sidebarBorder: '#2F2820',
    userBubble: '#1C1813',
    userBubbleBorder: '#3A322A'
  },
  typography: DEFAULT_TYPOGRAPHY
}

// 曜石黑——冷调纯黑、克制有光泽（用户自调试用，不设默认）。
export const obsidianTheme: DesktopTheme = {
  name: 'obsidian',
  label: '曜石黑',
  description: '深邃曜石黑——冷调纯黑、克制有光泽',
  colors: {
    background: '#0A0A0D',
    foreground: '#E6E7EB',
    card: '#101014',
    cardForeground: '#E6E7EB',
    muted: '#16161C',
    mutedForeground: '#7A7B86',
    popover: '#131318',
    popoverForeground: '#E6E7EB',
    primary: '#E6E7EB',
    primaryForeground: '#0A0A0D',
    secondary: '#1C1D24',
    secondaryForeground: '#C6C7D0',
    accent: '#1E1F28',
    accentForeground: '#D2D3DC',
    border: '#26272F',
    input: '#26272F',
    ring: '#6E7488',
    midground: '#6E7488',
    composerRing: '#6E7488',
    destructive: '#C04A4A',
    destructiveForeground: '#FEF2F2',
    sidebarBackground: '#070709',
    sidebarBorder: '#1C1D24',
    userBubble: '#141519',
    userBubbleBorder: '#2C2D37'
  },
  typography: DEFAULT_TYPOGRAPHY
}

export const BUILTIN_THEMES: Record<string, DesktopTheme> = {
  okgreen: okGreenTheme,
  trustblue: trustBlueTheme,
  ink: inkTheme,
  warmstone: warmStoneTheme,
  obsidian: obsidianTheme,
  nous: nousTheme,
  midnight: midnightTheme,
  ember: emberTheme,
  mono: monoTheme,
  cyberpunk: cyberpunkTheme,
  slate: slateTheme
}

export const BUILTIN_THEME_LIST = Object.values(BUILTIN_THEMES)

/** Skin used when nothing is persisted or the persisted name is retired. */
export const DEFAULT_SKIN_NAME = 'okgreen'
