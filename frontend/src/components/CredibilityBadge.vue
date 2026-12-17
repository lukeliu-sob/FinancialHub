<script setup lang="ts">
import type { CredibilityBadge } from "../types/api";

defineProps<{
  badge: CredibilityBadge;
}>();
</script>

<template>
  <span class="cred-badge" :class="`tone-${badge.tone}`" :title="badge.label">
    <strong>{{ badge.code }}</strong>
    <span>{{ badge.label }}</span>
  </span>
</template>
