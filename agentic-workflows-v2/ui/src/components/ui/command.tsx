import * as React from "react"
import { Command as CommandPrimitive } from "cmdk"

import { cn } from "@/lib/utils"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  InputGroup,
  InputGroupAddon,
} from "@/components/ui/input-group"
import { Search, Check } from "lucide-react"

function Command({
  className,
  ...props
}: React.ComponentProps<typeof CommandPrimitive>) {
  return (
    <CommandPrimitive
      data-slot="command"
      className={cn(
        "flex size-full flex-col overflow-hidden rounded-lg bg-popover p-1 text-popover-foreground",
        className
      )}
      {...props}
    />
  )
}

function CommandDialog({
  title = "Command Palette",
  description = "Search for a command to run...",
  children,
  className,
  showCloseButton = false,
  onOpenAutoFocus,
  onCloseAutoFocus,
  ...props
}: React.ComponentProps<typeof Dialog> &
  Pick<
    React.ComponentProps<typeof DialogContent>,
    "onOpenAutoFocus" | "onCloseAutoFocus"
  > & {
    title?: string
    description?: string
    className?: string
    showCloseButton?: boolean
  }) {
  return (
    <Dialog {...props}>
      <DialogContent
        className={cn(
          "top-1/3 translate-y-0 overflow-hidden rounded-lg p-0",
          className
        )}
        showCloseButton={showCloseButton}
        onOpenAutoFocus={onOpenAutoFocus}
        onCloseAutoFocus={onCloseAutoFocus}
      >
        <DialogHeader className="sr-only">
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {children}
      </DialogContent>
    </Dialog>
  )
}

function CommandInput({
  className,
  wrapperClassName,
  ...props
}: React.ComponentProps<typeof CommandPrimitive.Input> & {
  wrapperClassName?: string
}) {
  const inputRef = React.useRef<HTMLInputElement>(null)

  React.useEffect(() => {
    const input = inputRef.current
    const root = input?.closest("[cmdk-root]")
    if (!input || !root) return

    const syncActiveDescendant = () => {
      const selected = root.querySelector<HTMLElement>(
        '[cmdk-item][aria-selected="true"]'
      )
      if (selected?.id) {
        if (input.getAttribute("aria-activedescendant") !== selected.id) {
          input.setAttribute("aria-activedescendant", selected.id)
        }
      } else {
        input.removeAttribute("aria-activedescendant")
      }
    }

    syncActiveDescendant()
    const observer = new MutationObserver(syncActiveDescendant)
    observer.observe(root, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["aria-selected", "id"],
    })
    return () => observer.disconnect()
  }, [])

  return (
    <div
      data-slot="command-input-wrapper"
      className={cn("p-1 pb-0", wrapperClassName)}
    >
      <InputGroup className="h-9! rounded-md! border-el-control-border bg-el-subtle shadow-none! data-[slot=input-group-addon]:*:pl-2!">
        {/* outline-hidden: the InputGroup wrapper draws the focus ring. */}
        <CommandPrimitive.Input
          ref={inputRef}
          data-slot="command-input"
          className={cn(
            "w-full text-sm outline-hidden disabled:cursor-not-allowed disabled:opacity-50",
            className
          )}
          {...props}
        />
        <InputGroupAddon>
          <Search className="size-4 shrink-0 opacity-50" aria-hidden="true" />
        </InputGroupAddon>
      </InputGroup>
    </div>
  )
}

function CommandList({
  className,
  ...props
}: React.ComponentProps<typeof CommandPrimitive.List>) {
  return (
    <CommandPrimitive.List
      data-slot="command-list"
      // outline-hidden: the list is never a Tab stop — DOM focus stays in the
      // input and the active item is marked with data-selected.
      className={cn(
        "no-scrollbar max-h-72 scroll-py-1 overflow-x-hidden overflow-y-auto outline-hidden",
        className
      )}
      {...props}
    />
  )
}

function CommandEmpty({
  className,
  ...props
}: React.ComponentProps<typeof CommandPrimitive.Empty>) {
  return (
    <div role="status" aria-live="polite" aria-atomic="true">
      <CommandPrimitive.Empty
        data-slot="command-empty"
        className={cn("py-6 text-center text-sm", className)}
        {...props}
      />
    </div>
  )
}

function CommandGroup({
  className,
  ...props
}: React.ComponentProps<typeof CommandPrimitive.Group>) {
  return (
    <CommandPrimitive.Group
      data-slot="command-group"
      className={cn(
        "overflow-hidden p-1 text-foreground [[cmdk-group-heading]]:**:px-2 [[cmdk-group-heading]]:**:py-1.5 [[cmdk-group-heading]]:**:text-xs [[cmdk-group-heading]]:**:font-medium [[cmdk-group-heading]]:**:text-muted-foreground",
        className
      )}
      {...props}
    />
  )
}

function CommandSeparator({
  className,
  ...props
}: React.ComponentProps<typeof CommandPrimitive.Separator>) {
  return (
    <CommandPrimitive.Separator
      data-slot="command-separator"
      className={cn("-mx-1 h-px bg-border", className)}
      {...props}
    />
  )
}

function CommandItem({
  className,
  children,
  ...props
}: React.ComponentProps<typeof CommandPrimitive.Item>) {
  return (
    <CommandPrimitive.Item
      data-slot="command-item"
      // cmdk keeps DOM focus in the input, so the active item is its
      // data-selected state: the tint alone is under 3:1, so it also gets a
      // 2px accent-strong rail (>=3:1 on the menu), per the selected-row rule.
      className={cn(
        "group/command-item relative flex min-h-9 cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-sm select-none data-[disabled=true]:pointer-events-none data-[disabled=true]:opacity-50 data-[selected=true]:bg-el-subtle data-[selected=true]:text-foreground data-[selected=true]:shadow-[inset_2px_0_0_rgb(var(--el-accent-strong))] [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4 [svg]:*:data-[selected=true]:text-foreground",
        className
      )}
      {...props}
    >
      {children}
      <Check className="ml-auto opacity-0 group-has-data-[slot=command-shortcut]/command-item:hidden group-data-[checked=true]/command-item:opacity-100" />
    </CommandPrimitive.Item>
  )
}

function CommandShortcut({
  className,
  ...props
}: React.ComponentProps<"span">) {
  return (
    <span
      data-slot="command-shortcut"
      className={cn(
        "ml-auto text-xs tracking-widest text-muted-foreground group-data-[selected=true]/command-item:text-foreground",
        className
      )}
      {...props}
    />
  )
}

export {
  Command,
  CommandDialog,
  CommandInput,
  CommandList,
  CommandEmpty,
  CommandGroup,
  CommandItem,
  CommandShortcut,
  CommandSeparator,
}
