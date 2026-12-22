Build the viewer bundle (three.js 0.188.0, MIT; its license is in docs/src/THREE-LICENSE):

```bash
npm i --ignore-scripts three@0.188.0 esbuild@0.28.2
npx esbuild docs/src/viewer.js --bundle --minify --format=iife --outfile=docs/viewer.js
python demo/film/web.py     # docs/models.js and docs/designs/, from runs/film/scenes and runs/sweep2
```
