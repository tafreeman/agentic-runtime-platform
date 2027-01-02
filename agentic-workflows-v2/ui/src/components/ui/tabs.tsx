import * as React from "react"
import { cva, type VariantProps } from "class-variance-authority"
import { Tabs as TabsPrimitive } from "radix-ui"

import { cn } from "@/lib/utils"

function Tabs({
  className,
  orientation = "horizontal",
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Root>) {
  return (
    <TabsPrimitive.Root
      data-slot="tabs"
      data-orientation={orientation}
      className={cn(
        "group/tabs flex gap-2 data-[orientation=horizontal]:flex-col",
        className
      )}
      {...props}
    />
  )
}

const tabsListVariants = cva(
  "group/tabs-list inline-flex w-fit items-center justify-start border-b border-el-divider text-muted-foreground data-[orientation=vertical]:h-fit data-[orientation=vertical]:flex-col",
  {
    variants: {
      variant: {
        default: "bg-transparent",
        line: "gap-1 bg-transparent",
        page: "flex h-auto w-full items-center justify-start gap-6 overflow-x-auto border-b border-el-divider bg-transparent px-5 sm:px-8 lg:px-10",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

function TabsList({
  className,
  variant = "default",
  ...props
}: React.ComponentProps<typeof TabsPrimitive.List> &
  VariantProps<typeof tabsListVariants>) {
  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      data-variant={variant}
      className={cn(tabsListVariants({ variant }), className)}
      {...props}
    />
  )
}

const tabsTriggerVariants = cva(
  "relative inline-flex h-10 flex-1 items-center justify-center gap-1.5 whitespace-nowrap border-x-0 border-t-0 border-b-2 border-transparent bg-transparent px-3 text-[13px] font-semibold text-muted-foreground transition-colors hover:text-foreground focus-ring-inset disabled:pointer-events-none disabled:opacity-50 data-[state=active]:border-el-accent-strong data-[state=active]:text-foreground data-[orientation=vertical]:w-full data-[orientation=vertical]:justify-start [&_svg]:pointer-events-none [&_svg]:h-4 [&_svg]:w-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default: "",
        page: "-mb-px h-auto flex-none px-1 pb-3 pt-4 text-[13px] font-semibold text-el-muted hover:text-el-ink data-[state=active]:border-el-accent-strong data-[state=active]:text-el-ink",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

function TabsTrigger({
  className,
  variant = "default",
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Trigger> &
  VariantProps<typeof tabsTriggerVariants>) {
  return (
    <TabsPrimitive.Trigger
      data-slot="tabs-trigger"
      // The active rail is state-bearing, so it uses accent-strong (>=3:1);
      // focus draws inside the tab so the tab list's rule never clips it.
      className={cn(tabsTriggerVariants({ variant }), className)}
      {...props}
    />
  )
}

const tabsContentVariants = cva("flex-1 text-sm focus-ring", {
  variants: {
    variant: {
      default: "",
      page: "min-h-0 flex-1 overflow-y-auto p-5 sm:p-8 lg:p-10 focus-ring-inset data-[state=inactive]:hidden",
    },
  },
  defaultVariants: {
    variant: "default",
  },
})

function TabsContent({
  className,
  variant = "default",
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Content> &
  VariantProps<typeof tabsContentVariants>) {
  return (
    <TabsPrimitive.Content
      data-slot="tabs-content"
      // Radix makes the panel a Tab stop (tabIndex=0), so it needs a ring.
      className={cn(tabsContentVariants({ variant }), className)}
      {...props}
    />
  )
}

export {
  Tabs,
  TabsList,
  TabsTrigger,
  TabsContent,
  tabsListVariants,
  tabsTriggerVariants,
  tabsContentVariants,
}
