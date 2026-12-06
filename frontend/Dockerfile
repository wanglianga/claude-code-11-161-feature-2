# 构建阶段
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
# 使用国内 npm 镜像；项目内缓存规避容器内全局缓存权限问题
RUN npm config set registry https://registry.npmmirror.com \
    && npm install --no-audit --no-fund --cache /tmp/.npm-cache
COPY . .
RUN npm run build

# 运行阶段：nginx 托管静态资源并反代 /api
FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
