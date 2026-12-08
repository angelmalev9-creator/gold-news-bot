/* Публични настройки на сайта. supabaseKey е publishable ключ (предназначен за браузъра); RPC функциите
   дават само четене на FX данните. Ако е празно, сайтът чете директно от GitHub. */
window.FX_CFG = {
  supabaseUrl: "",
  supabaseKey: "",
  githubRaw: "https://raw.githubusercontent.com/angelmalev9-creator/gold-news-bot/main/data/fx_engine/web/",
  githubRawFallback: ["https://raw.githubusercontent.com/angelmalev9-creator/gold-news-bot/claude/project-thread-711o28/data/fx_engine/web/"]
};
