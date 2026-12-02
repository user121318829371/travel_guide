import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'home',
      component: () => import('@/views/HomeView.vue'),
    },
    {
      // 规划结果页：M3 起由 ItineraryView 承载三栏布局
      path: '/plan/:id',
      name: 'plan',
      component: () => import('@/views/ItineraryView.vue'),
      props: true,
    },
    {
      // 只读分享页（M4）：不暴露任何编辑能力
      path: '/s/:shareId',
      name: 'share',
      component: () => import('@/views/ShareView.vue'),
      props: true,
    },
    {
      // 协作邀请加入页（v2）：加入后获得编辑权限
      path: '/collab/:token',
      name: 'collab-join',
      component: () => import('@/views/JoinCollabView.vue'),
      props: true,
    },
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      redirect: '/',
    },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

export default router
