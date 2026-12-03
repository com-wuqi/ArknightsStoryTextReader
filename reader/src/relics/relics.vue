<template>
    <p v-if="loadError" role="alert">{{ loadError }}</p>
    <div class="ItemsList">
        <Item v-for="(iteminfo, itemcode, iidx) in rltable" :key="iidx" :itemInfo="iteminfo"></Item>
    </div>
</template>

<script>
import item from './item.vue'
import func from '../ASTRv2/func.js'
import source from '../ASTRv2/source.js'
export default {
    data(){
        return{
            rltable: {},
            server: func.server,
            loadError: '',
        }
    },
    async created(){
        try {
            const data = await source.getData(this.server, '/gamedata/excel/roguelike_topic_table.json');
            this.rltable = data.details.rogue_1.items;
        } catch (error) {
            this.loadError = `Could not load relics: ${error.message}`;
        }
    },
    components:{
        Item: item
    }
}
</script>

<style>
.ItemsList{
    margin: 0px 20px;
    display: flex;
    flex-wrap: wrap;
}
</style>