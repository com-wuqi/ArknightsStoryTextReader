<template>
  <div class="image-container">
    <n-image
      :class="{
        images: imgtype == 'images' || bgMode == 'full',
        backgrounds: imgtype == 'backgrounds' && bgMode == 'stripe',
      }"
      :src="imageUrl"
      :fallback-src="placeholder"
      :preview-disabled="imageUrl === placeholder"
      alt="Story illustration"
    />
  </div>
</template>

<script>
import func from "../func";
import { IMAGE_PLACEHOLDER, resolveAvgUrl } from "../source";
export default {
  data() {
    return {
      bgMode: func.bgMode,
      placeholder: IMAGE_PLACEHOLDER,
      imageUrl: IMAGE_PLACEHOLDER,
    };
  },
  props: {
    inputline: Object,
    background: {
      type: Boolean,
      default: false,
    },
  },
  computed: {
    imgtype() {
      return this.background ? "backgrounds" : "images";
    },
  },
  watch: {
    inputline: { handler: "loadImage", immediate: true },
    imgtype: "loadImage",
  },
  methods: {
    async loadImage() {
      const line = this.inputline;
      const imgtype = this.imgtype;
      this.imageUrl = IMAGE_PLACEHOLDER;
      const url = await resolveAvgUrl(imgtype, line?.attributes?.image);
      if (line === this.inputline && imgtype === this.imgtype) this.imageUrl = url;
    },
  },
};
</script>

<style>
.image-container {
  text-align: center;
}

.image-container n-image {
  display: block;
  margin: 0 auto;
}

.line .images img {
  max-width: 500px;
  max-height: 300px;
  /*horizontal center*/
  /* margin-left: calc(100vh/7*2); */
}

.line .backgrounds img {
  margin: 10px;
  /*horizontal center*/
  /* margin-left: calc(100vh/7*2); */
  height: 150px;
  width: 700px;
  object-fit: none !important;
}

@media (max-width: 750px) {
  .line .images img {
    margin-left: 5%;
    max-width: 90vw;
  }

  .line .backgrounds img {
    margin: 10px;
    max-width: 90vw;
    /*horizontal center*/
    margin-left: 5%;
    object-fit: scale-down !important;
  }
}
</style>
