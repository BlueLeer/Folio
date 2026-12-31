"""Generate fictional, image-only PDF exhibits. No text layer or embedded OCR."""
from PIL import Image,ImageDraw,ImageFont
from pathlib import Path
font='/System/Library/Fonts/PingFang.ttc'
def page(i,title,rows,n=1):
    img=Image.new('RGB',(1240,1610),'white')
    d=ImageDraw.Draw(img)
    def text(x,y,s,size=37,color='#212623',anchor='lt'):
        d.text((x,y),s,font=ImageFont.truetype(font,size,index=0),fill=color,anchor=anchor)
    text(94,85,'交 易 凭 证    /    业 务 归 档',29,'#49605a')
    text(1145,85,'模拟材料    ·    不具效力',28,'#8d7660','rt')
    d.line((95,151,1145,151),'#283e38',4)
    text(620,230,title,62,anchor='mt')
    text(620,350,'订单编号：YC-2026-031',33,anchor='mt')
    for j,s in enumerate(rows):
        y=464+j*124
        d.line((96,y-32,1144,y-32),'#cfd5d2',2)
        text(124,y,s,39)
    d.line((96,1465,1144,1465),'#81938a',2)
    text(96,1500,'教学演示专用     所有主体与交易均为虚构',27,'#687973')
    text(1145,1500,f'第 {n:02} 页',28,'#687973','rt')
    return img
names=['买卖合同','送货单','增值税专用发票','银行转账回单','退货确认单']
rows=[
['卖方：云川木业有限公司','买方：青禾家居有限公司','签约日期：2026-03-01','标的物：橡木板材  160  件','含税单价：800.00 元','合同总价：128,000.00 元','交货地点：青禾家居一号仓库'],
['发货人：云川木业有限公司','收货人：青禾家居有限公司','送货日期：2026-03-08','货品：橡木板材  160  件','签收人：王某（字迹不清）','备注：未附授权书'],
['销售方：云川木业有限公司','购买方：青禾家居有限公司','开票日期：2026-03-10','项目：橡木板材','价税合计：128,000.00 元','备注：教学票样，不可抵扣'],
['付款人：青禾家居有限公司','收款人：云川木业有限公司','转账日期：2026-03-15','转账金额：50,000.00 元','用途：木材货款  YC-2026-031','交易状态：已完成'],
['退货方：青禾家居有限公司','接收方：云川木业有限公司','退货日期：2026-03-20','退货数量：橡木板材  10  件','抵扣金额：8,000.00 元','双方确认从本订单应付货款中抵扣']]
for i,(title,r) in enumerate(zip(names,rows),1):
    extra=[] if i!=1 else [page(1,'买卖合同（续页）',['付款约定：收货后十日内付清货款','双方对账时应注明订单编号','质量异议及退货须双方书面确认','卖方：云川木业有限公司','买方：青禾家居有限公司','签约日期：2026-03-01'],2)]
    page(i,title,r).save(Path('samples')/f'{i:02}-{title}.pdf',save_all=True,append_images=extra,resolution=150,quality=91)
