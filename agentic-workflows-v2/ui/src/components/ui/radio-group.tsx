import * as React from "react"
import { RadioGroup as RadioGroupPrimitive } from "radix-ui"

import { cn } from "@/lib/utils"

const ARROW_KEYS = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"])

interface RadioGroupContextValue {
  readonly selectedValue: string | null | undefined
  readonly consumeArrowNavigation: () => boolean
}

const RadioGroupContext = React.createContext<RadioGroupContextValue>({
  selectedValue: undefined,
  consumeArrowNavigation: () => false,
})

function RadioGroup({
  className,
  value,
  defaultValue,
  onValueChange,
  onKeyDownCapture,
  onPointerDown,
  onBlur,
  ...props
}: React.ComponentProps<typeof RadioGroupPrimitive.Root>) {
  const [uncontrolledValue, setUncontrolledValue] = React.useState<
    string | null | undefined
  >(defaultValue)
  const currentValue = value !== undefined ? value : uncontrolledValue
  const pendingArrowNavigationRef = React.useRef(false)

  const handleValueChange = React.useCallback(
    (nextValue: string) => {
      if (value === undefined) {
        setUncontrolledValue(nextValue)
      }
      onValueChange?.(nextValue)
    },
    [onValueChange, value]
  )

  const consumeArrowNavigation = React.useCallback(() => {
    const pending = pendingArrowNavigationRef.current
    pendingArrowNavigationRef.current = false
    return pending
  }, [])

  const contextValue = React.useMemo<RadioGroupContextValue>(
    () => ({
      selectedValue: currentValue,
      consumeArrowNavigation,
    }),
    [consumeArrowNavigation, currentValue]
  )

  return (
    <RadioGroupContext.Provider value={contextValue}>
      <RadioGroupPrimitive.Root
        data-slot="radio-group"
        value={value}
        defaultValue={defaultValue}
        onValueChange={handleValueChange}
        onKeyDownCapture={(event) => {
          onKeyDownCapture?.(event)
          if (
            ARROW_KEYS.has(event.key) &&
            !event.altKey &&
            !event.ctrlKey &&
            !event.metaKey &&
            !event.shiftKey
          ) {
            pendingArrowNavigationRef.current = true
          } else if (event.key === "Tab") {
            pendingArrowNavigationRef.current = false
          }
        }}
        onPointerDown={(event) => {
          pendingArrowNavigationRef.current = false
          onPointerDown?.(event)
        }}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
            pendingArrowNavigationRef.current = false
          }
          onBlur?.(event)
        }}
        className={cn("grid gap-2", className)}
        {...props}
      />
    </RadioGroupContext.Provider>
  )
}

function RadioGroupItem({
  className,
  value,
  tabIndex,
  onFocus,
  ...props
}: React.ComponentProps<typeof RadioGroupPrimitive.Item>) {
  const { selectedValue, consumeArrowNavigation } =
    React.useContext(RadioGroupContext)
  const resolvedTabIndex =
    tabIndex ??
    (selectedValue != null ? (selectedValue === value ? 0 : -1) : undefined)

  return (
    <RadioGroupPrimitive.Item
      data-slot="radio-group-item"
      value={value}
      tabIndex={resolvedTabIndex}
      onFocus={(event) => {
        onFocus?.(event)
        // Radix clears its arrow-key flag on keyup, which can race ahead of
        // RovingFocusGroup's setTimeout focus handoff on fast taps or automated
        // keyboard events. Ensure arrow navigation always selects the focused radio.
        if (
          consumeArrowNavigation() &&
          event.currentTarget.getAttribute("aria-checked") !== "true"
        ) {
          event.currentTarget.click()
        }
      }}
      className={cn(
        "focus-ring disabled:cursor-not-allowed disabled:opacity-50",
        className
      )}
      {...props}
    />
  )
}

export { RadioGroup, RadioGroupItem }
