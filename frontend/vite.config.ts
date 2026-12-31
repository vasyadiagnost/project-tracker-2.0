import {defineConfig} from 'vite'
import tailwindcss from '@tailwindcss/vite'
export default defineConfig({
  plugins:[tailwindcss()],
  define:{'process.env.NODE_ENV':JSON.stringify('production')},
  build:{lib:{entry:'src/main.tsx',name:'Tracker',formats:['iife'],fileName:()=> 'app.js',cssFileName:'app'},target:'es2022'}
})
