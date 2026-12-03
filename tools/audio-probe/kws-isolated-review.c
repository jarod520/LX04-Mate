#define main continuous_driver_main
#include "driver.c"
#undef main

int main(int argc, char **argv) {
  if (argc != 6) return 2;
  SherpaOnnxKeywordSpotterConfig model = {0};
  model.feat_config.sample_rate = SAMPLE_RATE;
  model.feat_config.feature_dim = 80;
  model.model_config.transducer.encoder = argv[1];
  model.model_config.transducer.decoder = argv[2];
  model.model_config.transducer.joiner = argv[3];
  model.model_config.tokens = argv[4];
  model.model_config.num_threads = 1;
  model.model_config.provider = "cpu";
  model.max_active_paths = 4;
  model.keywords_score = 4.0f;
  model.keywords_threshold = 0.070f;
  model.keywords_buf = "\n";
  model.keywords_buf_size = 1;
  const SherpaOnnxKeywordSpotter *spotter = SherpaOnnxCreateKeywordSpotter(&model);
  if (!spotter) return 3;
  FILE *manifest = fopen(argv[5], "r");
  if (!manifest) return 4;
  struct KwEntry words[] = {
    {.tokens = "n ǐ h ǎo g āo d á", .label = "你好高达"},
    {.tokens = "x iǎo zh ì x iǎo zh ì", .label = "小智小智"},
    {.tokens = "q iè h uàn x iǎo ài", .label = "切换小爱"},
  };
  static int16_t pcm[35200];
  static float samples[35200];
  char path[256];
  unsigned int word;
  int rc = 0;
  while (fscanf(manifest, "%255s %u", path, &word) == 2) {
    if (word >= sizeof(words) / sizeof(*words)) { rc = 5; break; }
    FILE *clip = fopen(path, "rb");
    if (!clip) { rc = 6; break; }
    const size_t count = fread(pcm, sizeof(*pcm), 35200, clip);
    int excess = fgetc(clip);
    fclose(clip);
    if (!count || excess != EOF) { rc = 7; break; }
    for (size_t i = 0; i < count; i++) samples[i] = (float)pcm[i] / 32768.0f;
    int matched = run_l2_slice_verify(spotter, &words[word], 2.20f, 0.045f, 1400, samples, count, NULL);
    printf("%s\t%u\t%zu\t%d\n", path, word, count, matched);
    fflush(stdout);
  }
  fclose(manifest);
  SherpaOnnxDestroyKeywordSpotter(spotter);
  return rc;
}