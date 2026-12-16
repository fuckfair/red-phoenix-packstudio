<script setup lang="ts">
import logoDarkUrl from "../assets/brand/packstudio-logo-dark.svg";
import logoLightUrl from "../assets/brand/packstudio-logo-light.svg";

withDefaults(
  defineProps<{
    variant?: "light" | "dark";
    size?: "sm" | "md" | "lg";
    headingTag?: "h1" | "h2" | "h3" | "div";
    version?: string | null;
    subtitle?: string | null;
    stacked?: boolean;
  }>(),
  {
    variant: "light",
    size: "md",
    headingTag: "div",
    version: null,
    subtitle: null,
    stacked: false,
  }
);
</script>

<template>
  <div
    :class="[
      'brand-wordmark',
      `brand-wordmark--${variant}`,
      `brand-wordmark--${size}`,
      { 'brand-wordmark--stacked': stacked },
    ]"
  >
    <img
      :src="variant === 'dark' ? logoDarkUrl : logoLightUrl"
      alt="PackStudio Logo"
      class="brand-wordmark__logo"
      draggable="false"
    />
    <div class="brand-wordmark__text">
      <component :is="headingTag" class="brand-wordmark__headline">
        <span class="brand-wordmark__en">PackStudio</span>
        <span class="brand-wordmark__sep" aria-hidden="true"></span>
        <span class="brand-wordmark__cn">文物随型包装</span>
        <span v-if="version" class="brand-wordmark__ver">v{{ version }}</span>
      </component>
      <p v-if="subtitle" class="brand-wordmark__sub">{{ subtitle }}</p>
    </div>
  </div>
</template>

<style scoped>
.brand-wordmark {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
}

.brand-wordmark--md {
  gap: var(--space-3);
}

.brand-wordmark--stacked {
  flex-direction: column;
  text-align: center;
  gap: var(--space-4);
}

.brand-wordmark__logo {
  display: block;
  flex-shrink: 0;
  object-fit: contain;
}

.brand-wordmark--sm .brand-wordmark__logo {
  width: 34px;
  height: 34px;
}

.brand-wordmark--md .brand-wordmark__logo {
  width: 52px;
  height: 52px;
}

.brand-wordmark--lg .brand-wordmark__logo {
  width: 92px;
  height: 92px;
}

.brand-wordmark--dark .brand-wordmark__logo {
  border-radius: var(--radius-md);
  border: 1px solid var(--border-topbar);
}

.brand-wordmark__text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.brand-wordmark__headline {
  margin: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
  white-space: nowrap;
  line-height: 1.2;
}

.brand-wordmark--stacked .brand-wordmark__headline {
  justify-content: center;
  gap: var(--space-2);
}

.brand-wordmark__en {
  font-weight: 700;
  letter-spacing: -0.02em;
}

.brand-wordmark--sm .brand-wordmark__en {
  font-size: 15px;
}

.brand-wordmark--md .brand-wordmark__en {
  font-size: 20px;
}

.brand-wordmark--lg .brand-wordmark__en {
  font-size: 28px;
}

.brand-wordmark__sep {
  display: inline-block;
  width: 1px;
  height: 0.9em;
  flex-shrink: 0;
  opacity: 0.36;
}

.brand-wordmark__cn {
  font-weight: 600;
  letter-spacing: 0.06em;
}

.brand-wordmark--sm .brand-wordmark__cn {
  font-size: 12px;
}

.brand-wordmark--md .brand-wordmark__cn {
  font-size: 14px;
}

.brand-wordmark--lg .brand-wordmark__cn {
  font-size: 17px;
}

.brand-wordmark__ver {
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  line-height: 1.3;
  font-family: var(--font-mono);
}

.brand-wordmark__sub {
  margin: 2px 0 0;
  font-size: var(--text-xs);
  line-height: 1.3;
  white-space: nowrap;
}

/* Light variant (Xuan paper / warm white surface) */
.brand-wordmark--light .brand-wordmark__en {
  color: var(--text-primary);
}

.brand-wordmark--light .brand-wordmark__sep {
  background: var(--text-secondary);
}

.brand-wordmark--light .brand-wordmark__cn {
  color: var(--accent);
}

.brand-wordmark--light .brand-wordmark__ver {
  background: var(--accent-soft);
  color: var(--accent);
  border: 1px solid var(--accent-border);
}

.brand-wordmark--light .brand-wordmark__sub {
  color: var(--text-secondary);
}

/* Dark variant (Warm Charcoal topbar) */
.brand-wordmark--dark .brand-wordmark__en {
  color: var(--text-topbar);
}

.brand-wordmark--dark .brand-wordmark__sep {
  background: var(--text-topbar-muted);
}

.brand-wordmark--dark .brand-wordmark__cn {
  color: var(--accent-bright);
}

.brand-wordmark--dark .brand-wordmark__ver {
  background: var(--bg-topbar-elevated);
  color: var(--text-topbar-muted);
  border: 1px solid var(--border-topbar);
}

.brand-wordmark--dark .brand-wordmark__sub {
  color: var(--text-topbar-muted);
}
</style>
