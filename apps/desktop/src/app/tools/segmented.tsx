// Ok Agent: 工具模块共用的分段选择器（一行小按钮、选中高亮）。各工具的风格/模式选项都用它。
export function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
  disabled
}: {
  label: string
  value: T
  options: { id: T; label: string }[]
  onChange: (v: T) => void
  disabled?: boolean
}) {
  return (
    <div className="flex items-center gap-2">
      <span className="w-12 shrink-0 text-xs text-muted-foreground">{label}</span>
      <div className="flex flex-wrap gap-1">
        {options.map(o => (
          <button
            className={`rounded-md border px-2.5 py-1 text-xs transition disabled:opacity-60 ${
              value === o.id
                ? 'border-(--theme-primary) bg-(--theme-primary)/10 text-foreground'
                : 'border-(--ui-stroke-tertiary) text-muted-foreground hover:border-(--theme-primary) hover:text-foreground'
            }`}
            disabled={disabled}
            key={o.id}
            onClick={() => onChange(o.id)}
            type="button"
          >
            {o.label}
          </button>
        ))}
      </div>
    </div>
  )
}
