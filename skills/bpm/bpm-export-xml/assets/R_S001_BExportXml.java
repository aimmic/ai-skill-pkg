package cn.linkey.rulelib.S001;

import java.util.HashMap;
import java.util.Locale;

import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

import org.dom4j.DocumentHelper;
import org.dom4j.Element;

import cn.linkey.dao.Rdb;
import cn.linkey.doc.Document;
import cn.linkey.factory.BeanCtx;
import cn.linkey.rule.LinkeyRule;
import cn.linkey.util.Tools;

/**
 * 导出一条表单、页面或规则的完整标准 XML，不在服务器生成文件。
 * 支持 HTTP 和 WebService：有响应对象时输出 XML，否则直接返回完整 XML 字符串。
 * target_num 为目标编号，优先于 WF_OrUnid + target_type。
 *
 * @author Aimic
 * @since 2026-11-11
 */
public class R_S001_BExportXml implements LinkeyRule {
    @Override
    public String run(HashMap<String, Object> params) throws Exception {
        HttpServletResponse response = BeanCtx.getResponse();
        HttpServletRequest request = BeanCtx.getRequest();
        if (response != null) {
            response.setContentType("application/xml;charset=UTF-8");
            response.setHeader("Cache-Control", "no-store");
        }
        try {
            if (Tools.isBlank(BeanCtx.getUserid()) || "Anonymous".equalsIgnoreCase(BeanCtx.getUserid())) {
                return error(401, "LOGIN_REQUIRED", "请先登录后再导出。");
            }
            if (request != null && !"POST".equalsIgnoreCase(request.getMethod())) {
                if (response != null) { response.setHeader("Allow", "POST"); }
                return error(405, "POST_REQUIRED", "请使用 POST 请求。");
            }

            String number = parameter(params, "target_num");
            String type;
            String column;
            String value;
            if (!Tools.isBlank(number)) {
                if (number.length() > 200 || number.matches("(?s).*\\p{Cntrl}.*")) {
                    return error(400, "INVALID_NUMBER", "目标编号过长或包含控制字符。");
                }
                if (number.startsWith("F_") && number.length() > 2) {
                    type = "form";
                    column = "FORMNUMBER";
                } else if (number.startsWith("P_") && number.length() > 2) {
                    type = "page";
                    column = "PAGENUM";
                } else if (number.startsWith("R_") && number.length() > 2) {
                    type = "rule";
                    column = "RULENUM";
                } else {
                    return error(400, "INVALID_NUMBER", "target_num 必须是以 F_、P_ 或 R_ 开头的目标对象编号。");
                }
                value = number;
            } else {
                value = parameter(params, "WF_OrUnid");
                type = parameter(params, "target_type").toLowerCase(Locale.ROOT);
                if (Tools.isBlank(value) || Tools.isBlank(type)) {
                    return error(400, "MISSING_PARAMETERS", "未指定 target_num 时，WF_OrUnid 和 target_type 必须同时提供。");
                }
                if (!"form".equals(type) && !"page".equals(type) && !"rule".equals(type)) {
                    return error(400, "INVALID_TYPE", "target_type 只支持 form、page、rule。");
                }
                if (value.length() > 200 || value.contains(",") || value.matches("(?s).*\\p{Cntrl}.*")) {
                    return error(400, "INVALID_ID", "WF_OrUnid 必须是单个有效记录 ID。");
                }
                column = "WF_ORUNID";
            }

            String tableName = "form".equals(type) ? "BPM_FORMLIST"
                    : "page".equals(type) ? "BPM_PAGELIST" : "BPM_RULELIST";
            // 表和字段仅来自固定映射，用户输入始终使用参数绑定。
            String sql = "select * from " + tableName + " where " + column + "=?";
            if (!Tools.isBlank(number)) {
                // 空时间排在最后；相同时间用唯一 ID 保持选择稳定。
                sql += " order by case when WF_LASTMODIFIED is null then 1 else 0 end,"
                        + " WF_LASTMODIFIED desc, WF_ORUNID desc";
            }
            Document[] docs = Rdb.getAllDocumentsBySql(null, tableName, sql, 1, 1, new Object[] { value });
            if (docs == null) {
                return error(500, "EXPORT_FAILED", "目标对象查询失败，请检查服务端日志。");
            }
            if (docs.length == 0) {
                return error(404, "RECORD_NOT_FOUND", "未找到指定目标对象。");
            }
            Document doc = docs[0];
            if (docs.length != 1 || doc == null || doc.isNull()
                    || Tools.isBlank(doc.g("WF_OrUnid")) || !value.equals(doc.g(column))) {
                return error(500, "INVALID_RECORD", "目标对象记录不完整或与查询条件不符。");
            }

            doc.s("WF_OrTableName", tableName);
            org.dom4j.Document xml = DocumentHelper.createDocument();
            xml.setXMLEncoding("UTF-8");
            Element item = xml.addElement("documents").addElement("Items");
            for (String name : doc.getAllItemsName()) {
                item.addElement("WFItem").addAttribute("name", name).setText(doc.g(name));
            }
            doc.clear();
            // Encode carriage returns so XML parsers preserve the exact source line endings.
            String result = xml.asXML().replace("\r", "&#13;");
            if (response == null) {
                return result;
            }
            response.setHeader("X-BPM-Record-Count", "1");
            response.getWriter().write(result);
            return "";
        } catch (IllegalArgumentException ex) {
            return error(400, "INVALID_PARAMETERS", "参数重复或格式无效，请每个目标参数只传一个值。");
        } catch (Exception ex) {
            BeanCtx.log(ex, "E", "R_S001_BExportXml 导出失败");
            if (response != null && response.isCommitted()) {
                throw ex;
            }
            if (response != null) { response.resetBuffer(); }
            return error(500, "EXPORT_FAILED", "导出失败，请检查服务端日志。");
        }
    }

    private String parameter(HashMap<String, Object> params, String name) {
        if (params != null && params.containsKey(name)) {
            Object value = params.get(name);
            return value == null ? "" : value.toString().trim();
        }
        HttpServletRequest request = BeanCtx.getRequest();
        String[] values = request == null ? null : request.getParameterValues(name);
        if (values == null || values.length == 0) {
            return "";
        }
        if (values.length != 1) {
            throw new IllegalArgumentException("Repeated parameter");
        }
        return values[0].trim();
    }

    private String error(int status, String code, String message) throws Exception {
        org.dom4j.Document xml = DocumentHelper.createDocument();
        xml.setXMLEncoding("UTF-8");
        xml.addElement("error").addAttribute("code", code).addElement("message").setText(message);
        HttpServletResponse response = BeanCtx.getResponse();
        if (response == null) {
            return xml.asXML();
        }
        response.setStatus(status);
        response.getWriter().write(xml.asXML());
        return "";
    }
}
