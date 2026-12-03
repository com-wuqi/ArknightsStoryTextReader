<template>
  <n-space vertical class="searchpage">
    <n-text depth="3">
      仅搜索标题、关卡编号和简介，不包含完整剧情。 / Searches story titles, codes, and synopses, not full dialogue.
    </n-text>
    <n-flex :wrap="false">
      <n-input
        v-model:value="searchValue"
        placeholder="关键词 / Keywords"
        @keyup.enter="search"
      />
      <n-button type="info" @click="search">
        <template #icon><n-icon><SearchIcon /></n-icon></template>
        Search
      </n-button>
    </n-flex>
    <n-text v-if="submitted && !results.length" depth="3">无匹配结果 / No matching stories.</n-text>
    <n-collapse :key="submitted" arrow-placement="right" :default-expanded-names="[results[0]?.id]">
      <n-collapse-item v-for="event in results" :key="event.id" :name="event.id">
        <template #header>{{ event.name }} ({{ event.stories.length }})</template>
        <n-list>
          <n-list-item v-for="(story, index) in event.stories" :key="index">
            <n-thing>
              <template #header>
                {{ story.storyCode }} {{ story.storyName }} {{ story.avgTag }}
              </template>
              <template #header-extra>
                <n-text v-if="story.unavailable" depth="3">暂无剧情文本 / Story text unavailable</n-text>
                <n-button v-else secondary type="info" @click="loadStory(story.storyTxt)">
                  <template #icon><n-icon><OpenIcon /></n-icon></template>
                  Read
                </n-button>
              </template>
              <template #description>{{ story.synopsis }}</template>
            </n-thing>
          </n-list-item>
        </n-list>
      </n-collapse-item>
    </n-collapse>
  </n-space>
</template>

<script>
import { SearchOutlined, OpenInNewOutlined } from "@vicons/material";

export default {
  data() {
    return {
      searchValue: "",
      submitted: "",
      results: [],
      events: Object.values(JSON.parse(window.sessionStorage.getItem("menudata") || "{}")),
      synopsis: JSON.parse(window.sessionStorage.getItem("infodata") || "{}"),
    };
  },
  components: {
    SearchIcon: SearchOutlined,
    OpenIcon: OpenInNewOutlined,
  },
  methods: {
    search() {
      this.submitted = this.searchValue.trim().toLocaleLowerCase();
      this.results = [];
      if (!this.submitted) return;

      for (const event of this.events) {
        const stories = [];
        for (const story of event.infoUnlockDatas ?? []) {
          if (!story.storyTxt) continue;
          const synopsis = this.synopsis[story.storyTxt];
          const fields = [story.storyName, story.storyCode, story.avgTag, synopsis];
          if (fields.some((field) => typeof field === "string" && field.toLocaleLowerCase().includes(this.submitted))) {
            stories.push({ ...story, synopsis });
          }
        }
        if (stories.length) this.results.push({ id: event.id, name: event.name, stories });
      }
    },
    loadStory(storyTxt) {
      this.$router.push({
        path: `/${this.$route.params.server}/content`,
        query: { f: storyTxt },
      });
    },
  },
};
</script>

<style>
.searchpage {
  margin: 3% auto;
  width: min(90%, 860px);
}
</style>
