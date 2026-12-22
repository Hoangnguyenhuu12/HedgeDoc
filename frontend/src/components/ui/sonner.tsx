import { CircleCheckIcon, OctagonXIcon } from "lucide-react";
import { Toaster as Sonner, type ToasterProps } from "sonner";

const Toaster = (props: ToasterProps) => (
  <Sonner
    position="top-center"
    className="toaster group"
    icons={{
      success: <CircleCheckIcon className="size-4" />,
      error: <OctagonXIcon className="size-4 text-destructive" />,
    }}
    style={
      {
        "--normal-bg": "var(--popover)",
        "--normal-text": "var(--popover-foreground)",
        "--normal-border": "var(--border)",
        "--border-radius": "var(--radius)",
        fontFamily: "inherit",
      } as React.CSSProperties
    }
    {...props}
  />
);

export { Toaster };
