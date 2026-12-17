import { createRouter, createWebHistory } from 'vue-router'
import WorkspacePage from './pages/WorkspacePage.vue'
import TaskPage from './pages/TaskPage.vue'
import RunPage from './pages/RunPage.vue'
import EvaluationPage from './pages/EvaluationPage.vue'
import SkillsPage from './pages/SkillsPage.vue'
import KnowledgePage from './pages/KnowledgePage.vue'
import SettingsPage from './pages/SettingsPage.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'workspace', component: WorkspacePage },
    { path: '/tasks', name: 'tasks', component: TaskPage },
    { path: '/runs/:runId', name: 'run', component: RunPage, props: true },
    { path: '/evaluations', name: 'evaluations', component: EvaluationPage },
    { path: '/skills', name: 'skills', component: SkillsPage },
    { path: '/knowledge', name: 'knowledge', component: KnowledgePage },
    { path: '/settings', name: 'settings', component: SettingsPage },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
