(() => {
    'use strict';
    const NS = 'http://www.w3.org/2000/svg';
    const W = 400, H = 320, white = '#ffffff', ink = '#253447';
    const palette = [
        ['yellow', '#ffd447', 'Жёлтый'],
        ['orange', '#ff9651', 'Оранжевый'],
        ['red', '#ec525c', 'Красный'],
        ['pink', '#f28eb8', 'Розовый'],
        ['purple', '#ad8bea', 'Фиолетовый'],
        ['blue', '#6095ec', 'Синий'],
        ['sky', '#8dd8f5', 'Голубой'],
        ['mint', '#78d7bc', 'Мятный'],
        ['green', '#79b652', 'Зелёный'],
        ['sand', '#e4bc8b', 'Песочный'],
        ['brown', '#a96f51', 'Коричневый'],
        ['black', '#536074', 'Серый'],
        ['white', white, 'Белый (ластик)']
    ];
    // Original, hand-authored outlines. Each named shape is individually paintable.
    // Unnamed accent strokes are fixed, noninteractive and never cover clicks.
    const shape = (tag, attrs, label = null) => ({tag, attrs, label});
    const p = (d, label) => shape('path',{d},label);
    const c = (cx,cy,r,label) => shape('circle',{cx,cy,r},label);
    const e = (cx,cy,rx,ry,label) => shape('ellipse',{cx,cy,rx,ry},label);
    const line = d => shape('path',{d,fill:'none'});
    const dot = (cx,cy,r=3.5) => shape('circle',{cx,cy,r,fill:ink,stroke:'none'});
    const rect = (x,y,width,height,rx,label) => shape('rect',{x,y,width,height,rx},label);
    const background = () => shape('rect',{x:0,y:0,width:W,height:H,stroke:'none'},'Фон');
    const pictures = [
        {
            id:'pizza', name:'Пицца', icon:'🍕',
            shapes:[
                background(),
                e(200,165,155,134,'Тарелка'),
                e(200,165,126,112,'Корочка пиццы'),
                e(200,165,108,94,'Сырная начинка'),
                c(157,111,15,'Кружок томата 1'), c(232,122,16,'Кружок томата 2'),
                c(115,177,14,'Кружок томата 3'), c(204,182,17,'Кружок томата 4'),
                c(281,173,13,'Кружок томата 5'), c(164,229,14,'Кружок томата 6'),
                // Mushrooms: caps and stems as one generously-sized region.
                p('M172 145Q163 144 164 135Q168 116 188 118Q204 119 207 137Q209 145 199 145H192V156Q183 159 176 156V145Z','Гриб 1'),
                p('M230 220Q222 220 222 212Q227 193 244 194Q261 196 265 212Q267 220 257 220H251V231Q242 234 234 231V220Z','Гриб 2'),
                p('M142 155Q125 132 111 143Q106 158 142 155Z','Листик 1'),
                p('M260 146Q260 125 278 132Q291 145 260 146Z','Листик 2'),
                p('M181 205Q171 190 151 194Q150 210 181 205Z','Листик 3'),
                p('M221 251Q235 231 255 240Q254 255 221 251Z','Листик 4'),
                line('M151 109h.01 M163 119h.01 M230 114h.01 M238 127h.01 M113 169h.01 M122 179h.01 M202 173h.01 M210 189h.01 M279 167h.01 M285 179h.01 M163 223h.01 M172 235h.01'),
                line('M101 234Q103 239 110 243 M285 95Q293 101 298 110 M90 153q2 -12 7 -20 M206 56q16 0 28 4')
            ]
        },
        {
            id:'cat', name:'Котёнок', icon:'🐱',
            shapes:[
                background(),
                e(198,288,145,20,'Коврик'),
                p('M254 227Q281 233 299 207Q324 169 339 195Q354 222 325 258Q304 284 251 271Z','Хвост'),
                p('M146 189Q115 216 124 257Q132 282 162 288H240Q271 282 277 252Q284 218 251 189Z','Туловище'),
                e(200,244,40,44,'Животик'),
                e(153,277,28,17,'Левая лапка'), e(244,277,28,17,'Правая лапка'),
                p('M114 121Q93 100 105 53Q110 36 123 49L161 81Z','Левое ушко'),
                p('M284 121Q305 99 296 53Q292 36 278 49L239 81Z','Правое ушко'),
                p('M117 88L116 62L145 88Z','Внутри левого ушка'),
                p('M283 88L285 62L255 88Z','Внутри правого ушка'),
                p('M106 144Q105 99 143 84Q194 61 254 83Q292 101 294 144Q298 184 257 201Q200 224 143 201Q102 184 106 144Z','Мордочка'),
                e(166,137,19,23,'Левый глаз'), e(234,137,19,23,'Правый глаз'),
                dot(169,137,8), dot(231,137,8),
                shape('circle',{cx:172,cy:134,r:2.5,fill:white,stroke:'none'}),
                shape('circle',{cx:234,cy:134,r:2.5,fill:white,stroke:'none'}),
                e(143,171,15,8,'Левая щёчка'), e(258,171,15,8,'Правая щёчка'),
                p('M186 159Q200 153 214 159Q209 174 200 174Q191 174 186 159Z','Носик'),
                line('M200 174V181Q193 191 183 183 M200 181Q207 191 217 183 M121 163L82 155 M120 177L81 182 M279 164L318 156 M280 178L319 184'),
                line('M143 277v6 M153 277v6 M234 277v6 M244 277v6')
            ]
        },
        {
            id:'balloon', name:'Воздушный шар', icon:'🎈',
            shapes:[
                background(),
                p('M16 84Q36 59 59 70Q70 42 100 49Q132 53 130 82Q151 83 152 101Q149 116 127 116H38Q7 116 16 84Z','Левое облако'),
                p('M283 38Q300 18 320 30Q337 5 358 21Q379 34 371 52Q392 57 386 75H278Q264 64 270 49Q273 42 283 38Z','Правое облако'),
                p('M0 278Q35 245 81 258Q112 219 153 249Q204 210 256 248Q307 232 343 258Q377 248 400 267V320H0Z','Холмы'),
                p('M139 87Q163 33 220 30Q277 36 300 88Q328 146 258 211Q234 230 232 244H208Q204 229 180 211Q112 148 139 87Z','Купол шара'),
                p('M220 30Q173 65 171 122Q168 187 208 244H218Q201 181 201 120Q203 65 220 30Z','Левая полоса'),
                p('M220 30Q266 65 269 122Q271 187 232 244H222Q240 181 239 120Q237 65 220 30Z','Правая полоса'),
                line('M208 244L200 268 M232 244L240 268'),
                rect(192,266,56,35,6,'Корзина'),
                line('M194 279H246 M202 280V299 M220 280V299 M238 280V299'),
                p('M48 224Q56 213 63 223Q70 213 78 224Q69 235 63 235Q55 235 48 224Z','Птица 1'),
                p('M323 148Q331 137 338 147Q345 137 353 148Q344 159 338 159Q330 159 323 148Z','Птица 2')
            ]
        },
        {
            id:'rocket', name:'Ракета', icon:'🚀',
            shapes:[
                background(),
                c(72,79,31,'Планета'),
                p('M31 86Q65 59 112 67Q131 71 113 81Q79 101 35 99Q19 96 31 86Z','Кольцо планеты'),
                c(330,215,34,'Луна'),
                c(320,205,7,'Кратер 1'), c(343,222,10,'Кратер 2'),
                p('M56 185L62 201L80 202L66 213L70 231L56 220L41 231L46 213L32 202L49 201Z','Звезда 1'),
                p('M330 39L336 55L354 56L340 67L344 85L330 74L315 85L320 67L306 56L323 55Z','Звезда 2'),
                p('M276 108L282 120L296 122L286 131L289 145L276 136L263 145L266 131L256 122L270 120Z','Звезда 3'),
                p('M174 248Q155 267 171 291L182 279L200 309L215 280L227 291Q245 264 224 248Z','Огонь двигателя'),
                p('M185 252Q180 273 200 292Q220 272 214 252Z','Середина пламени'),
                p('M156 188L123 221L130 253L171 224Z','Левое крыло'),
                p('M244 188L277 221L270 253L229 224Z','Правое крыло'),
                p('M200 39Q151 74 148 130Q146 186 172 235H228Q254 186 252 130Q249 74 200 39Z','Корпус ракеты'),
                p('M200 39Q168 62 156 99Q200 111 244 99Q232 62 200 39Z','Нос ракеты'),
                c(200,147,35,'Рамка иллюминатора'),
                c(200,147,23,'Стекло иллюминатора'),
                rect(174,235,52,16,5,'Двигатель'),
                line('M189 151l3 -13 M198 135l7 -6')
            ]
        }
    ];

    const drawing = document.getElementById('drawing');
    const pictureControls = document.getElementById('pictures');
    const paletteControls = document.getElementById('palette');
    const status = document.getElementById('creativeStatus');
    const undoBtn = document.getElementById('undoColor'), redoBtn = document.getElementById('redoColor');
    const resetBtn = document.getElementById('resetDrawing'), dialog = document.getElementById('resetDialog');
    const pngBtn = document.getElementById('downloadPng'), svgBtn = document.getElementById('downloadSvg');
    const chosenSwatch = document.getElementById('chosenSwatch');
    const chosenName = document.getElementById('chosenColor');
    const paintedCount = document.getElementById('paintedCount');
    const drawingTitle = document.getElementById('drawing-title');
    const paletteButtons = [], pictureButtons = [];
    const states = pictures.map(pic => ({
        colors: pic.shapes.filter(part => part.label).map(() => white), undo:[], redo:[]
    }));
    let selected = 0, selectedColor = palette[0], svg = null, regions = [];

    function createSvg(tag, attrs) {
        const node = document.createElementNS(NS, tag);
        Object.entries(attrs).forEach(([key,value]) => node.setAttribute(key, String(value)));
        return node;
    }
    function report(message) { status.textContent = message; }
    function state() { return states[selected]; }
    function colorName(value) { return palette.find(t => t[1] === value)?.[2] || 'Цвет'; }

    function chooseColor(index) {
        selectedColor = palette[index];
        paletteButtons.forEach((button,i) => button.setAttribute('aria-pressed',String(i===index)));
        chosenSwatch.dataset.color = selectedColor[0];
        chosenName.textContent = 'Цвет: '+selectedColor[2];
    }
    function updateDrawing() {
        const current = state();
        regions.forEach((region,i) => {
            region.setAttribute('fill', current.colors[i]);
            region.setAttribute('aria-label', region.dataset.name + ': ' + colorName(current.colors[i]));
        });
        const count = current.colors.filter(color => color !== white).length;
        paintedCount.textContent = 'Раскрашено '+count+'/'+regions.length;
        undoBtn.disabled = current.undo.length === 0;
        redoBtn.disabled = current.redo.length === 0;
        resetBtn.disabled = count === 0;
    }
    function remember(current) {
        current.undo.push(current.colors.slice());
        if (current.undo.length > 100) current.undo.shift();
        current.redo = [];
    }
    function paint(index) {
        const current = state();
        if (current.colors[index] === selectedColor[1]) return;
        remember(current);
        current.colors[index] = selectedColor[1];
        updateDrawing();
        report(regions[index].dataset.name + ': ' + selectedColor[2].toLowerCase()+'.');
    }
    function renderPicture(index) {
        selected = index;
        pictureButtons.forEach((button,i) => button.setAttribute('aria-pressed',String(i===index)));
        const pic = pictures[index];
        drawingTitle.textContent = pic.icon + ' ' + pic.name;
        svg = createSvg('svg',{
            width:W,height:H,viewBox:`0 0 ${W} ${H}`,
            role:'group','aria-label':'Раскраска «'+pic.name+'»'
        });
        const title = createSvg('title',{}); title.textContent = pic.name; svg.append(title);
        regions = [];
        for (const part of pic.shapes) {
            const node = createSvg(part.tag, {
                stroke:ink,'stroke-width':3,'stroke-linejoin':'round','stroke-linecap':'round',fill:white,...part.attrs
            });
            if (part.label) {
                const i = regions.length;
                node.dataset.area = String(i);
                node.dataset.name = part.label;
                node.setAttribute('role','button');
                node.setAttribute('tabindex','0');
                node.addEventListener('click',() => paint(i));
                node.addEventListener('keydown',e => {
                    if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        if (!e.repeat) paint(i);
                    }
                });
                regions.push(node);
            } else {
                node.setAttribute('aria-hidden','true');
                node.setAttribute('pointer-events','none');
            }
            svg.append(node);
        }
        drawing.replaceChildren(svg);
        updateDrawing();
        report('Открыта раскраска «'+pic.name+'».');
    }
    function resetNow() {
        const current = state();
        if (!current.colors.some(color=>color!==white)) return;
        remember(current);
        current.colors = current.colors.map(()=>white);
        updateDrawing(); report('Рисунок очищен. Это действие можно отменить.');
    }
    undoBtn.addEventListener('click',() => {
        const current = state();
        if (!current.undo.length) return;
        current.redo.push(current.colors.slice());
        current.colors = current.undo.pop();
        updateDrawing(); report('Последнее действие отменено.');
    });
    redoBtn.addEventListener('click',() => {
        const current = state();
        if (!current.redo.length) return;
        current.undo.push(current.colors.slice());
        current.colors = current.redo.pop();
        updateDrawing(); report('Действие повторено.');
    });
    resetBtn.addEventListener('click',() => {
        if (resetBtn.disabled) return;
        if (typeof dialog.showModal === 'function') {
            dialog.returnValue = 'cancel'; dialog.showModal();
        } else if (window.confirm('Очистить текущий рисунок? Это действие можно отменить.')) resetNow();
    });
    dialog.addEventListener('close',() => {
        if (dialog.returnValue === 'reset') resetNow();
        if (resetBtn.disabled) (undoBtn.disabled ? paletteButtons[0] : undoBtn).focus();
        else resetBtn.focus();
    });

    function exportedSvg() {
        const copy = svg.cloneNode(true);
        // Keep only the trusted authored vector artwork, explicit fills and instructions-free title.
        copy.removeAttribute('role');
        copy.removeAttribute('aria-label');
        copy.querySelectorAll('[data-area]').forEach(node => {
            for (const attr of ['data-area','data-name','role','tabindex','aria-label']) node.removeAttribute(attr);
        });
        return new Blob([new XMLSerializer().serializeToString(copy)],{type:'image/svg+xml;charset=utf-8'});
    }
    function download(blob,name) {
        const fileUrl = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = fileUrl; link.download = name;
        document.body.append(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(fileUrl),30000);
    }
    svgBtn.addEventListener('click',() => {
        download(exportedSvg(),'restopark-'+pictures[selected].id+'.svg');
        report('Готово: SVG сохраняется на устройство.');
    });
    pngBtn.addEventListener('click',async () => {
        if (pngBtn.disabled) return;
        pngBtn.disabled = true;
        const id = pictures[selected].id;
        try {
            // The page's strict CSP permits data images, not Blob images.
            // Decode only the locally generated, trusted vector for raster export.
            const dataUrl = await new Promise((resolve,reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result); reader.onerror = reject;
                reader.readAsDataURL(exportedSvg());
            });
            const image = new Image();
            await new Promise((resolve,reject) => {
                image.onload = resolve; image.onerror = reject; image.src = dataUrl;
            });
            const canvas = document.createElement('canvas');
            canvas.width = W*3; canvas.height = H*3;
            const context = canvas.getContext('2d');
            if (!context) throw Error('Нет холста');
            context.fillStyle = white; context.fillRect(0,0,canvas.width,canvas.height);
            context.drawImage(image,0,0,canvas.width,canvas.height);
            const blob = await new Promise(resolve => canvas.toBlob(resolve,'image/png'));
            if (!blob) throw Error('Не удалось создать PNG');
            download(blob,'restopark-'+id+'.png');
            report('Готово: PNG 1200 × 960 сохраняется на устройство.');
        } catch (_) {
            report('Не удалось создать PNG. Сохрани рисунок в SVG.');
        } finally {
            pngBtn.disabled = false;
        }
    });

    pictures.forEach((pic,index) => {
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'picture-choice';
        button.dataset.picture = pic.id;
        const icon = document.createElement('span'); icon.className = 'picture-icon';
        icon.setAttribute('aria-hidden','true'); icon.textContent = pic.icon;
        const label = document.createElement('span'); label.textContent = pic.name;
        button.append(icon,label);
        button.addEventListener('click',() => { if (selected !== index) renderPicture(index); });
        pictureButtons.push(button); pictureControls.append(button);
    });
    palette.forEach(([key,value,name],index) => {
        const button = document.createElement('button'); button.type = 'button'; button.className = 'swatch';
        button.dataset.color = key; button.title = name; button.setAttribute('aria-label',name);
        const mark = document.createElement('span'); mark.textContent = '✓'; mark.setAttribute('aria-hidden','true');
        button.append(mark); button.addEventListener('click',() => chooseColor(index));
        paletteButtons.push(button); paletteControls.append(button);
    });
    chooseColor(0);
    renderPicture(0);
})();
